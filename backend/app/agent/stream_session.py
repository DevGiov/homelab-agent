"""Stream Session Manager per il controllo dello streaming e aggregazione metriche.

Gestisce lo stato di stop/pause/resume, il calcolo dei token/secondo,
il buffer di stato live per la riconnessione e il broadcasting multi-subscriber.

Lo stato terminale (`completed`, `error`, `stopped`) e il suo broadcast avvengono sotto lo stesso lock, e chi legge lo
stream chiede `drained()` sotto quel lock: un generatore SSE non chiude mai prima di aver consegnato il `final`
(ISS-49b). `iter_sse` è il generatore comune delle risposte SSE di un turno.
"""
import asyncio
import contextvars
import json
import logging
import queue
import threading
import time
from typing import Any, AsyncIterator, Awaitable, Callable, Dict, List, Optional, Tuple

from app.agent import background_gate, guest_gate
from app.agent.context_usage import ContextUsage
from app.agent.reasoning_record import ReasoningRecord
from app.security import flows
from app.security.provider_grant import ProviderGrant
from app.users import roles

logger = logging.getLogger(__name__)

# Dopo tanti secondi senza eventi lo stream manda un commento `: ping`: tiene vivo il collegamento dietro un proxy e dice
# al client che il turno è ancora in corso (watchdog del frontend)
HEARTBEAT_SECONDS = 15.0
# Il proxy inverso non deve accumulare lo stream: arriva a pezzi mentre il modello genera
SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
# Ogni quanto il generatore controlla disconnessione, fine del turno e battito
_POLL_SECONDS = 0.25


def sse_data(item: Any) -> str:
    return f"data: {json.dumps(item, ensure_ascii=False)}\n\n"


class StreamSession:
    def __init__(self, thread_id: str, task: str = "", mode: Optional[str] = None):
        self.thread_id = thread_id
        self.task = task
        # None finché il router non decide (`set_mode`); una modalità forzata dall'utente è nota subito
        self.mode = mode
        self.mode_decided = False
        self.status = "running"  # running, paused, completed, stopped, error
        self.stop_event = threading.Event()
        self.pause_event = threading.Event()
        self.pause_event.set()  # Inizialmente non in pausa
        self.start_time = time.time()
        self.completed_time: Optional[float] = None
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.total_tokens = 0
        self.llm_duration_s = 0.0
        self.tok_per_s = 0.0
        # Quanto contesto usa il turno (finestra, prompt più grande, blocchi del prompt): `context_usage` delle metriche
        self.context = ContextUsage()
        # Il ragionamento usato dalle chiamate del turno: `reasoning` delle metriche
        self.reasoning_used = ReasoningRecord()

        self.reasoning_content = ""
        self.partial_content = ""
        # L'etichetta dei prompt che hanno scritto il testo trasmesso (app.agent.llm_calls): chi lo legge ad alta voce decide
        # con questa se dirlo. None: non si sa
        self.content_tag: Optional[flows.Tag] = None
        # Quando (time.monotonic) è partito il primo pezzo del testo che è ancora la risposta, per le metriche del turno
        self.first_answer_at: Optional[float] = None
        self.active_tool: Optional[str] = None
        self.plan_steps: Optional[List[str]] = None
        self.plan_structure: Optional[Dict[str, Any]] = None
        self.execution_trace: Optional[List[Dict[str, Any]]] = None
        # L'ultima nota di avanzamento del modello (ISS-64) e quella di ogni passo, per indice
        self.progress_note: Optional[str] = None
        self._step_notes: Dict[Any, str] = {}
        # Quando è iniziato ogni passo ancora aperto, per (indice, tool): ne esce `duration_ms` all'evento di fine (W17)
        self._step_started: Dict[Tuple[Any, Any], List[float]] = {}
        # La richiesta su cui il turno si sta sospendendo (evento `approval_required`), per lo `sync`
        self.approval: Optional[Dict[str, Any]] = None
        self.stop_note_id = ""  # il messaggio con la nota dello stop, che riceve il testo già scritto
        self.incognito = False
        self.incognito_lost = False  # il client ha più messaggi di quelli che il server tiene (`incognito_keep`)
        # L'utente ha chiesto questa risposta al provider scelto, oltre il suo livello o il tetto (app.security.provider_grant)
        self.provider_grant: Optional[ProviderGrant] = None
        self.deleted = False  # la conversazione è stata eliminata mentre il turno lavorava
        self.halted: Optional[str] = None  # perché il server ha fermato il turno di un ospite (app.agent.guest_gate)
        self.final_response: Optional[Dict[str, Any]] = None
        self.error: Optional[str] = None
        # Chiamate andate al modello locale invece che al provider scelto: una per (da, a, motivo)
        self.fallbacks: List[Dict[str, str]] = []
        # I blocchi di `show_ui` del turno, per chi si riaggancia (app.ui)
        self.ui_blocks: List[Dict[str, Any]] = []
        # Chi registra i passi (il lavoratore di un task li salva in task_events): riceve ogni evento `step`
        self.on_step: Optional[Callable[[Dict[str, Any]], None]] = None
        # La pausa di un turno finisce da sola dopo qualche minuto; quella di un task dura fino a "Riprendi" o "Annulla"
        self.pause_waits_forever = False

        self.subscribers: List[queue.Queue] = []
        # Rientrante: lo stato terminale e il suo broadcast stanno sotto lo stesso lock
        self._lock = threading.RLock()
        # Scatta quando il turno ha consegnato `final`, `error` o la sentinella, o è stato fermato: chi deve lavorare
        # "dopo la risposta" (memoria del turno) aspetta questo
        # Il turno di chi non è l'amministratore: il suo ruolo e la sua conversazione salvata (app.api.guest_runner)
        self.guest_role: Optional[roles.Role] = None
        self.guest_chat: Optional[str] = None
        self.guest_alongside: Optional[str] = None  # il modello con cui va avanti anche se lavora l'amministratore
        self.guest_saved = threading.Event()
        self.guest_saved.set()  # la sua risposta è già nella conversazione salvata, o non ci va
        self.delivered = threading.Event()
        # Solo `create_session` conta il turno per il lavoro in background; la chiusura è una sola (final, errore, stop,
        # sentinella, sessione sostituita o tolta)
        self._turn_accounted = False
        self._turn_closed = False

    def is_active(self) -> bool:
        """Indica se il processo di elaborazione è attualmente in corso (running o paused)."""
        return self.status in ("running", "paused") and not self.stop_event.is_set()

    @property
    def keep(self) -> bool:
        """Il turno si scrive nella conversazione. Chi scrive lo legge con il lock del thread (`agent_runner._thread_lock`)."""
        return not (self.incognito or self.deleted)

    def is_stopped(self) -> bool:
        return self.stop_event.is_set() or self.status == "stopped"

    def is_paused(self) -> bool:
        return not self.pause_event.is_set() or self.status == "paused"

    def is_finished(self) -> bool:
        return self.status in ("completed", "stopped", "error")

    def _account_turn(self) -> None:
        """Il turno stream conta per il lavoro in background. Chiamato da `create_session`, una volta sola."""
        with self._lock:
            if self._turn_accounted:
                return
            self._turn_accounted = True
        background_gate.turn_started()

    def _close_turn(self) -> None:
        """Il turno non è più in streaming. Una volta sola, così final e sentinella non chiudono due volte."""
        with self._lock:
            if not self._turn_accounted or self._turn_closed:
                return
            self._turn_closed = True
        background_gate.turn_finished()

    def stop(self) -> None:
        with self._lock:
            self.status = "stopped"
            self.completed_time = time.time()
            self.stop_event.set()
            self.pause_event.set()  # Sblocca se era in attesa su pausa
            self.broadcast({"type": "status", "status": "stopped"})
        self._close_turn()
        self.delivered.set()
        logger.info(f"StreamSession[{self.thread_id}]: stop impostato")

    def pause(self) -> None:
        if self.is_active():
            self.status = "paused"
            self.pause_event.clear()
            self.broadcast({"type": "status", "status": "paused"})
            logger.info(f"StreamSession[{self.thread_id}]: pausa impostata")

    def resume(self) -> None:
        if self.is_active():
            self.status = "running"
            self.pause_event.set()
            self.broadcast({"type": "status", "status": "running"})
            logger.info(f"StreamSession[{self.thread_id}]: ripresa impostata")

    def set_mode(self, mode: str) -> None:
        """Il router ha deciso la modalità del turno: la sessione la ricorda (snapshot `sync`, messaggio live) e la UI
        la riceve con l'evento `mode`."""
        self.mode = mode
        self.mode_decided = True
        self.put({"type": "mode", "mode": mode})

    def record_metrics(self, m: Optional[Dict[str, Any]]) -> None:
        if not m:
            return
        self.prompt_tokens += m.get("prompt_tokens", 0)
        self.completion_tokens += m.get("completion_tokens", 0)
        self.total_tokens += m.get("total_tokens", (m.get("prompt_tokens", 0) + m.get("completion_tokens", 0)))
        self.llm_duration_s += m.get("duration_s", 0.0)
        if m.get("tok_per_s"):
            self.tok_per_s = float(m["tok_per_s"])
        self.context.note_prompt_tokens(m.get("prompt_tokens", 0), current_llm_role_var.get())

    def get_metrics(self) -> Dict[str, Any]:
        end_time = self.completed_time or time.time()
        duration_s = round(end_time - self.start_time, 2)
        llm_duration_s = round(self.llm_duration_s, 2)
        active_time = llm_duration_s if llm_duration_s > 0 else duration_s
        fallback_tok_per_s = round(self.completion_tokens / max(active_time, 0.001), 1)
        reported_tok_per_s = self.tok_per_s if getattr(self, "tok_per_s", 0) > 0 else fallback_tok_per_s
        metrics = {
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
            "duration_s": duration_s,
            "llm_duration_s": llm_duration_s,
            "tok_per_s": round(reported_tok_per_s, 1),
        }
        usage = self.context.snapshot()
        if usage is not None:
            metrics["context_usage"] = usage
        reasoning = self.reasoning_used.snapshot()
        if reasoning is not None:
            metrics["reasoning"] = reasoning
        return metrics

    def note_content(self, tag: flows.Tag) -> None:
        """Prima del testo che segue: l'etichetta di ciò che l'ha scritto. Sale e non scende per tutto il turno."""
        with self._lock:
            self.content_tag = flows.join(self.content_tag, tag)

    def put(self, event: Any) -> None:
        """
        Riceve eventi di streaming (interfaccia compatibile con queue.Queue).
        Aggiorna il buffer di stato live e inoltra a tutti i subscriber connessi.

        `final`, `error` e la sentinella cambiano lo stato terminale: stato e broadcast sotto lo stesso lock.
        """
        if event is None:
            with self._lock:
                if self.status == "running":
                    self.status = "completed"
                    self.completed_time = time.time()
                self.broadcast(None)
            self._close_turn()
            self.delivered.set()
            return

        ev_type = event.get("type") if isinstance(event, dict) else None
        if ev_type in ("final", "error"):
            with self._lock:
                self._apply_terminal(event)
                self.broadcast(event)
            self._close_turn()
            self.delivered.set()
            return

        # Aggiornamento del buffer e broadcast insieme, sotto il lock: chi si aggancia (`attach`) vede lo snapshot e i soli
        # eventi successivi, senza duplicati
        with self._lock:
            if ev_type == "reasoning":
                self.reasoning_content += event.get("delta", "")
            elif ev_type == "content":
                self.partial_content += event.get("delta", "")
                if self.first_answer_at is None and event.get("delta"):
                    self.first_answer_at = time.monotonic()
            elif ev_type == "content_reset":
                self.partial_content = ""
                self.first_answer_at = None  # quel testo non era la risposta
            elif ev_type == "approval_required":
                self.approval = {k: v for k, v in event.items() if k != "type"}
            elif ev_type == "plan":
                self.plan_steps = event.get("plan_steps")
                self.plan_structure = event.get("plan_structure")
            elif ev_type == "metrics":
                raw_m = event.get("metrics")
                self.record_metrics(raw_m)
                event = {"type": "metrics", "metrics": self.get_metrics()}
            elif ev_type == "progress":
                self.progress_note = event.get("text")
                if self.progress_note and event.get("index") is not None:
                    self._step_notes[event["index"]] = self.progress_note
            elif ev_type == "step":
                # La nota del passo viaggia con i suoi eventi: chi li registra (la traccia, i `task_events`) la ha
                note = self._step_notes.get(event.get("index"))
                if note:
                    event = {**event, "note": note}
                event = self._with_duration(event)
                self._record_step(event)
            elif ev_type == "ui_block":
                self.ui_blocks.append(event.get("block"))
            elif ev_type == "provider_fallback":
                note = {k: event[k] for k in ("from", "to", "reason", "granted") if event.get(k)}
                if note not in self.fallbacks:
                    self.fallbacks.append(note)
            self.broadcast(event)

    def _apply_terminal(self, event: Dict[str, Any]) -> None:
        if event["type"] == "error":
            self.status = "error"
            self.completed_time = time.time()
            self.error = event.get("error")
            return
        self.status = "completed"
        self.completed_time = time.time()
        self.final_response = event.get("response")
        if isinstance(self.final_response, dict):
            if not self.partial_content and self.final_response.get("response"):
                self.partial_content = self.final_response.get("response")
            if not self.reasoning_content and self.final_response.get("reasoning_content"):
                self.reasoning_content = self.final_response.get("reasoning_content")

    def attach(self, always: bool) -> Tuple[queue.Queue, Optional[Dict[str, Any]]]:
        """Iscrive un client e ne prende lo snapshot `sync` nello stesso istante (sotto il lock di `put`): lo snapshot e gli
        eventi che seguono non si sovrappongono. `always`: lo snapshot c'è sempre (aggancio a un turno in corso); senza,
        solo se il turno ha già prodotto qualcosa (modalità decisa, ragionamento, testo, ripiego, pausa)."""
        with self._lock:
            sub = self.subscribe()
            started = always or bool(self.reasoning_content or self.partial_content or self.fallbacks or self.is_paused()
                                     or self.mode_decided)
            return sub, self.get_snapshot() if started else None

    def drained(self, sub: queue.Queue) -> bool:
        """Il turno è finito e al subscriber non resta nulla da leggere. Letto sotto il lock con cui `put` cambia stato e
        inoltra: non può vedere lo stato terminale senza il suo evento già in coda."""
        with self._lock:
            return not self.is_active() and sub.empty()

    def _with_duration(self, event: Dict[str, Any]) -> Dict[str, Any]:
        """All'evento di fine di un passo che questa sessione ha visto iniziare aggiunge `duration_ms`. Un passo ripreso
        dopo un'approvazione ha una sessione nuova e non ha inizio: la durata non c'è (l'attesa non è lavoro). Chiamate in
        parallelo con lo stesso tool e indice si accoppiano nell'ordine: la durata è un'approssimazione per eccesso."""
        key = (event.get("index"), event.get("tool"))
        if event.get("phase") == "start":
            self._step_started.setdefault(key, []).append(time.monotonic())
        elif event.get("phase") == "end" and self._step_started.get(key) and event.get("duration_ms") is None:
            started = self._step_started[key].pop(0)
            event = {**event, "duration_ms": max(0, round((time.monotonic() - started) * 1000))}
        return event

    def _record_step(self, event: Dict[str, Any]) -> None:
        """Il passo in corso è il tool attivo; un passo finito entra nella traccia (lo `sync` di chi si riaggancia)."""
        if event.get("phase") == "start":
            self.active_tool = event.get("tool")
        else:
            self.active_tool = None
            entry = {"step_id": event.get("index"), "tool_name": event.get("tool"), "summary": event.get("summary"),
                     "ok": event.get("ok")}
            for key in ("note", "images"):
                if event.get(key):
                    entry[key] = event[key]
            self.execution_trace = [*(self.execution_trace or []), entry]
        if self.on_step is not None:
            try:
                self.on_step(event)
            except Exception as e:
                logger.warning(f"StreamSession[{self.thread_id}]: passo non registrato: {e}")

    def broadcast(self, event: Any) -> None:
        """Inoltra un evento a tutti i subscriber attivi."""
        with self._lock:
            for sub in list(self.subscribers):
                try:
                    sub.put_nowait(event)
                except Exception:
                    pass

    def subscribe(self) -> queue.Queue:
        """Registra un nuovo client subscriber e restituisce la sua coda dedicata."""
        with self._lock:
            sub: queue.Queue = queue.Queue()
            self.subscribers.append(sub)
            return sub

    def unsubscribe(self, sub: queue.Queue) -> None:
        """Rimuove un subscriber disconnesso."""
        with self._lock:
            if sub in self.subscribers:
                self.subscribers.remove(sub)

    def get_snapshot(self) -> Dict[str, Any]:
        """Restituisce lo stato attuale per l'evento di sincronizzazione iniziale ('sync')."""
        return {
            "type": "sync",
            "status": self.status,
            "mode": self.mode,
            "tool_used": self.active_tool,
            "reasoning_content": self.reasoning_content,
            "content": self.partial_content,
            "execution_trace": self.execution_trace,
            "plan_steps": self.plan_steps,
            "plan_structure": self.plan_structure,
            "approval": self.approval,
            "is_paused": self.is_paused(),
            "metrics": self.get_metrics(),
            "fallbacks": list(self.fallbacks),
            "progress_note": self.progress_note,
            "ui_blocks": list(self.ui_blocks),
        }


async def iter_sse(sess: StreamSession, is_disconnected: Callable[[], Awaitable[bool]], *,
                   snapshot_always: bool, label: str) -> AsyncIterator[str]:
    """Gli eventi SSE di un turno per un client che si iscrive alla sessione (`StreamSession.attach`): prima lo snapshot
    `sync` (sempre, o solo se il turno ha già prodotto qualcosa), poi ogni evento man mano che arriva, un commento `: ping` dopo `HEARTBEAT_SECONDS` di silenzio, infine `[DONE]`.

    Esce alla sentinella, a un client disconnesso o quando il turno è finito e la coda è vuota: quest'ultimo controllo è
    `StreamSession.drained`, sotto il lock con cui lo stato terminale e il `final` vengono inoltrati, quindi un `final`
    non si perde (ISS-49b). Il generatore si disiscrive sempre."""
    sub_q, snapshot = sess.attach(snapshot_always)
    try:
        if snapshot is not None:
            yield sse_data(snapshot)
        last_sent = time.monotonic()
        while True:
            if await is_disconnected():
                logger.info(f"Client SSE disconnesso per thread '{label}'. L'elaborazione continua in background.")
                break
            if sess.drained(sub_q):
                break
            try:
                item = await asyncio.to_thread(sub_q.get, timeout=_POLL_SECONDS)
            except queue.Empty:
                if time.monotonic() - last_sent >= HEARTBEAT_SECONDS:
                    last_sent = time.monotonic()
                    yield ": ping\n\n"
                continue
            if item is None:
                break
            last_sent = time.monotonic()
            yield sse_data(item)
    finally:
        sess.unsubscribe(sub_q)
        yield "data: [DONE]\n\n"


# Una sessione finita resta per chi si riaggancia subito dopo; poi la conversazione si rilegge dal database (ISS-36)
FINISHED_KEEP_SECONDS = 600.0

_active_sessions: Dict[str, StreamSession] = {}
_sessions_lock = threading.Lock()
current_session_var: contextvars.ContextVar[Optional[StreamSession]] = contextvars.ContextVar("current_session_var", default=None)
# Il ruolo della chiamata al modello in corso (`LLMProvider.chat`): le metriche del prompt lo leggono per sapere se contano
# per il contesto del turno (la chiamata che riassume la conversazione no)
current_llm_role_var: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("current_llm_role_var", default=None)


def turn_stopped() -> bool:
    """Il turno (o il task) in corso è stato fermato dall'utente: nessun'altra chiamata al modello, ricerca o tool."""
    sess = current_session_var.get()
    return bool(sess is not None and sess.is_stopped())


def _forget_finished() -> None:
    """Toglie le sessioni finite da più di `FINISHED_KEEP_SECONDS`. Chiamare con `_sessions_lock`."""
    limit = time.time() - FINISHED_KEEP_SECONDS
    for thread_id, sess in list(_active_sessions.items()):
        if sess.is_finished() and sess.completed_time is not None and sess.completed_time < limit:
            del _active_sessions[thread_id]
            sess._close_turn()


def create_session(thread_id: str, task: str = "", mode: Optional[str] = None) -> StreamSession:
    """Registra lo stream di un turno e lo segna attivo per il lavoro in background.

    Non lo lega al contesto di chi chiama (un thread che vive oltre il turno, come quello di un canale): una sessione
    fermata resterebbe lì e fermerebbe il lavoro successivo. `current_session_var` la imposta chi esegue il turno.

    Il turno di un ospite non conta per il lavoro in background, così «c'è un turno in corso» vuol dire un turno
    dell'amministratore; uno dell'amministratore ferma quello di un ospite."""
    with _sessions_lock:
        _forget_finished()
        previous = _active_sessions.get(thread_id)
        sess = StreamSession(thread_id, task=task, mode=mode)
        _active_sessions[thread_id] = sess
    # Prima il nuovo, poi la chiusura del vecchio: il contatore non passa da zero mentre si sostituisce la sessione
    admin = roles.current() is None
    if admin:
        sess._account_turn()
    if previous is not None:
        previous._close_turn()
    if admin:
        guest_gate.preempt()  # dopo il conto: chi controlla «è libero?» sotto il lock lo vede o viene fermato
    return sess


def get_session(thread_id: str) -> Optional[StreamSession]:
    with _sessions_lock:
        return _active_sessions.get(thread_id)


def remove_session(thread_id: str) -> None:
    with _sessions_lock:
        sess = _active_sessions.pop(thread_id, None)
    if sess is not None:
        sess._close_turn()
