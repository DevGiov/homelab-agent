"""Esecuzione dei piani multi-step come Saga: log write-ahead per step e rollback LIFO (dichiarativo, poi LLM).

Il rollback usa le dichiarazioni di `tool_catalog` (le stesse del ritorno indietro dei task): le inverse calcolate dal
registry mentre il passo girava (`effects`, con lo stato di prima), oppure, se il registry non le ha calcolate, dalle
dichiarazioni con gli argomenti e il risultato del passo. In un task, un passo annullato dal rollback scrive l'evento
`revert` del suo effetto: il ritorno indietro del task non lo annulla una seconda volta."""
import json
import logging
import uuid
from datetime import UTC, datetime
from typing import Any, Callable, Dict, List, Optional

from app.agent import llm_calls, tool_catalog, turn_checkpoints
from app.agent.mode_policy import get_mode_policy
from app.agent.step_events import emit_approval, emit_plan, emit_step, step_summary
from app.agent.stream_session import current_session_var, turn_stopped
from app.agent.tool_catalog import extract_output_var, get_tool_catalog
from app.llm import roles
from app.registry.manager import get_registry_manager
from app.security import approvals, auto_review, flows
from app.security.approval_question import question
from app.security.flows import Tag
from app.security.provenance import Provenance
from app.ui import blocks, choices

logger = logging.getLogger("graph")

SESSION_PAUSE_TIMEOUT_SECONDS = 300
# Le note dell'utente non cambiano un piano già deciso: il riepilogo le elenca (T2_CONTRACT, punto 1)
UNAPPLIED_NOTES = "Note non applicate al piano:"


def topological_sort_steps(steps: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Ordina gli step in ordine topologico basato su depends_on."""
    if not steps:
        return []
    sorted_steps = []
    remaining = list(steps)
    executed_ids = set()

    while remaining:
        ready = [s for s in remaining if s.get("depends_on") is None or s.get("depends_on") in executed_ids]
        if not ready:
            ready = [remaining[0]]

        for step in ready:
            sorted_steps.append(step)
            remaining.remove(step)
            step_id = step.get("id")
            if step_id is not None:
                executed_ids.add(step_id)

    return sorted_steps


class ExecutionLog:
    """Transaction log entry per un singolo step (WAL pattern)."""
    def __init__(self, step: dict, tool_name: str, args: dict):
        self.step = step
        self.tool_name = tool_name
        self.args = args
        self.result = None
        self.error = None
        self.timestamp_start = datetime.now(UTC)
        self.timestamp_end = None
        self.rollback_executed = False
        self.rollback_error = None
        # Gli effetti che il registry ha calcolato per il passo (`{"effect", "event_id"}`); None se non li ha calcolati
        self.effects: Optional[List[Dict[str, Any]]] = None
        # Gli eventi `effect` del task annullati dal rollback
        self.undone_effects: List[int] = []
        # Il revisore della modalità auto ha approvato ({reason, class}) o rifiutato ({reason, class}) il passo
        self.auto_approved: Optional[Dict[str, Any]] = None
        # La scelta dell'utente sulla richiesta del passo ({action, at})
        self.user_decision: Optional[Dict[str, Any]] = None

    def to_dict(self) -> dict:
        out = {
            "step_id": self.step.get("id"),
            "tool_name": self.tool_name,
            "args": self.args,
            "result": self.result,
            "error": self.error,
            "timestamp_start": self.timestamp_start.isoformat(),
            "timestamp_end": self.timestamp_end.isoformat() if self.timestamp_end else None,
            "rollback_executed": self.rollback_executed,
            "rollback_error": self.rollback_error,
            "effects": self.effects,
        }
        if self.auto_approved:
            out["auto_approved"] = self.auto_approved
        if self.user_decision:
            out["user_decision"] = self.user_decision
        return out

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ExecutionLog":
        """Dallo stato di un piano sospeso: `step` più i campi di `to_dict`."""
        entry = cls(data["step"], data["tool_name"], data["args"])
        entry.result, entry.error = data.get("result"), data.get("error")
        entry.timestamp_start = datetime.fromisoformat(data["timestamp_start"])
        entry.timestamp_end = datetime.fromisoformat(data["timestamp_end"]) if data.get("timestamp_end") else None
        entry.rollback_executed, entry.rollback_error = data.get("rollback_executed", False), data.get("rollback_error")
        entry.effects = data.get("effects")
        entry.auto_approved, entry.user_decision = data.get("auto_approved"), data.get("user_decision")
        return entry


def _compensations(log: ExecutionLog) -> Optional[List[tuple]]:
    """Le chiamate che annullano il passo, ciascuna con l'evento `effect` del task che annulla (o None); None se il passo
    non è reversibile. Un errore se l'inversa non si può calcolare."""
    if log.effects is not None:
        if not all(item["effect"]["reversible"] for item in log.effects):
            return None
        return [(item["effect"]["inverse"], item.get("event_id")) for item in log.effects]
    calls = tool_catalog.inverse_calls(log.tool_name, log.args, log.result, None)
    return None if calls is None else [({"tool": c["tool"], "args": c["args"]}, None) for c in calls]


def _result_tag(tool_name: str, arguments: Optional[Dict[str, Any]], result: Any) -> Tag:
    """Il tag intrinseco del risultato di un tool, per l'anteprima del passo (W17)."""
    return flows.result_tag(tool_name, arguments, result)


def _keep_effects(log: ExecutionLog, collected: tool_catalog.EffectCollector) -> None:
    """Gli effetti del passo calcolati dal registry, se li ha calcolati: il rollback usa le loro inverse."""
    if collected.recorded:
        log.effects = list(collected.items)


def execute_rollback_for_step(log: ExecutionLog, tools_catalog: list[dict], execute: Callable[[str, Dict[str, Any]], Any]) -> bool:
    """
    Esegue il rollback per un singolo step, usando info dichiarative e popolamento template.
    `execute(tool, args)` esegue la compensazione: il piano passa dal ToolRegistryManager (guardrail, controllo delle
    uscite, audit), come per i passi. Una compensazione che chiederebbe una conferma non si esegue: la richiesta viene
    chiusa e il passo resta da annullare a mano (il rollback non sospende il piano).
    Ritorna True se successo, False se fallito.
    """
    tool_name = log.tool_name
    step_id = log.step.get("id")

    try:
        compensations = _compensations(log)
    except Exception as e:
        logger.error(f"Step {step_id}: inversa di `{tool_name}` non calcolabile: {e}")
        log.rollback_executed = False
        log.rollback_error = f"Inversa non calcolabile: {e}"
        return False
    if compensations is None:
        logger.warning(f"Step {step_id}: tool `{tool_name}` non è reversibile, impossibile rollback")
        log.rollback_executed = False
        log.rollback_error = "Tool non reversibile"
        return False

    for call, event_id in compensations:
        rollback_tool, rollback_args = call["tool"], call["args"]
        logger.info(f"Rollback step {step_id}: `{rollback_tool}` con args {rollback_args}")
        try:
            rollback_result = execute(rollback_tool, rollback_args)
        except Exception as e:
            log.rollback_executed = False
            log.rollback_error = str(e)
            logger.error(f"Eccezione nel rollback per step {step_id}: {e}")
            return False
        if isinstance(rollback_result, dict) and rollback_result.get("approval_required"):
            request_id = rollback_result.get("request_id")
            if request_id:
                approvals.resolve_approval(request_id, action="deny", resolved_by="system:rollback")
            log.rollback_executed = False
            log.rollback_error = "Serve una conferma: va annullato a mano"
            logger.warning(f"Rollback step {step_id}: `{rollback_tool}` chiede una conferma, non eseguito")
            return False
        if isinstance(rollback_result, dict) and rollback_result.get("error"):
            log.rollback_executed = False
            log.rollback_error = rollback_result["error"]
            logger.error(f"Rollback fallito per step {step_id}: {rollback_result['error']}")
            return False
        if event_id is not None:
            log.undone_effects.append(event_id)

    log.rollback_executed = True
    logger.info(f"Rollback riuscito per step {step_id}")
    return True


def _known_inverses(log: ExecutionLog) -> List[str]:
    try:
        compensations = _compensations(log)
    except Exception:
        return []
    return [call["tool"] for call, _ in compensations or []]


def generate_rollback_plan_with_llm(execution_log: List[ExecutionLog], task: str, error_context: str, model: Optional[str] = None,
                                    *, tag: Tag) -> Optional[str]:
    """
    Usa l'LLM per generare un piano di rollback contestuale quando quello dichiarativo non basta.
    """
    log_summary = "\n".join([
        f"- Step {e.step.get('id')}: `{e.tool_name}`({e.args}) → {'OK ' + json.dumps(e.result, default=str)[:200] if not e.error else 'ERROR: ' + str(e.error)}"
        for e in execution_log
    ])
    # Compensazioni dichiarate per i passi riusciti: il modello non deve indovinare nomi di tool
    known = [f"- `{e.tool_name}` → `{tool}`" for e in execution_log if not e.error for tool in _known_inverses(e)]
    known_block = ("Known compensating tools:\n" + "\n".join(known) + "\n\n") if known else ""

    prompt = f"""Language Directive: Respond in the language used in the task.
An execution plan failed after these steps:
{log_summary}

Original task: {task}
Error context: {error_context}

{known_block}Generate a rollback plan to revert to the initial state. Only steps that succeeded (OK) changed the
state; the failed step needs no rollback. Undo them in reverse order, one numbered line per step:
the action, the tool (a known compensating tool when listed, otherwise "manual action") and its arguments.

Rollback plan:"""

    # Senza ragionamento: con il thinking attivo il modello esauriva i token prima di scrivere il piano
    plan_res = llm_calls.call_llm(prompt, system_prompt="You are an expert at undoing changes made to services and infrastructure.", max_tokens=1024, temperature=0.3, model=model, stream_mode="none", tag=tag, role=roles.ROLLBACK)
    plan = plan_res.get("content", "") if isinstance(plan_res, dict) else ""
    return plan.strip() if plan else None


def _session_stopped() -> bool:
    """Stop e pausa della sessione di streaming, come nell'agent loop: la pausa attende fino a 5 minuti (quella di un
    task fino alla ripresa o all'annullamento)."""
    sess = current_session_var.get()
    if not sess:
        return False
    if not sess.is_stopped():
        sess.pause_event.wait(timeout=None if sess.pause_waits_forever else SESSION_PAUSE_TIMEOUT_SECONDS)
    return sess.is_stopped()


class _PlanRun:
    """Esecuzione di un piano come Saga: passi in ordine, rollback al primo errore.

    Una richiesta di approvazione non è un errore: il piano si sospende sul passo, senza rollback, e riprende da lì quando
    l'utente decide (`resume`). Un rifiuto conta come errore del passo, quindi annulla i passi già eseguiti.
    """

    def __init__(self, plan_struct: Dict[str, Any], task: str, thread_id: Optional[str], security_mode: str,
                 model: Optional[str], meta: Optional[Dict[str, Any]] = None, tag: Any = None):
        self.plan_struct = plan_struct
        # Sensibilità del turno: gli argomenti dei passi li ha scritti il modello che ha steso il piano; sale con i risultati
        self.tag: Tag = flows.join(tag)
        self.task = task
        self.thread_id = thread_id
        self.security_mode = security_mode
        self.model = model
        self.meta = meta or {}
        self.steps = topological_sort_steps(plan_struct.get("steps", []))
        self.index = 0
        self.context_vars: Dict[str, Any] = {}
        self.execution_log: List[ExecutionLog] = []
        self.exec_lines = [
            f"🚀 **Avvio esecuzione reale del piano MetaMCP**: *'{task}'*\n",
            "### Esito Esecuzione Tool Real-Time:\n"
        ]
        self.has_error = False
        self.stopped = False
        self.unapplied_notes: List[str] = []
        # La chiave del budget del revisore della modalità auto per questa esecuzione del piano (resta dopo una ripresa)
        self.review_turn = uuid.uuid4().hex

    def _checkpoint(self) -> Dict[str, Any]:
        return {
            "plan_struct": self.plan_struct, "task": self.task, "thread_id": self.thread_id, "security_mode": self.security_mode,
            "model": self.model, "meta": self.meta, "index": self.index, "context_vars": self.context_vars,
            "execution_log": [{"step": e.step, **e.to_dict()} for e in self.execution_log], "exec_lines": self.exec_lines,
            "tag": self.tag.to_dict(), "unapplied_notes": self.unapplied_notes, "review_turn": self.review_turn,
        }

    @classmethod
    def restore(cls, state: Dict[str, Any]) -> "_PlanRun":
        run = cls(state["plan_struct"], state["task"], state["thread_id"], state["security_mode"], state["model"], state["meta"],
                  state.get("tag"))
        run.index, run.context_vars, run.exec_lines = state["index"], state["context_vars"], state["exec_lines"]
        run.execution_log = [ExecutionLog.from_dict(e) for e in state["execution_log"]]
        run.unapplied_notes = list(state.get("unapplied_notes") or [])
        run.review_turn = state.get("review_turn") or run.review_turn
        return run

    def _step_status(self, position: int) -> str:
        """Lo stato del passo come lo mostra la Web UI (`PlanNode.status`)."""
        if position >= len(self.execution_log):
            return "pending"
        log = self.execution_log[position]
        if log.rollback_executed:
            return "rolled_back"
        if log.error:
            return "failed"
        return "success" if log.timestamp_end else "running"

    def _nodes(self) -> List[Dict[str, Any]]:
        """I passi con il loro stato, per chi guarda. Senza argomenti: non servono e possono contenere dati riservati."""
        return [{"id": str(step.get("id", i + 1)), "tool_name": step.get("tool", ""),
                 "description": step.get("description", ""),
                 "depends_on": [] if step.get("depends_on") is None else [str(step["depends_on"])],
                 "status": self._step_status(i)}
                for i, step in enumerate(self.steps)]

    def _publish_plan(self) -> None:
        nodes = self._nodes()
        emit_plan([node["description"] or node["tool_name"] for node in nodes], nodes)

    def _plan_text(self) -> str:
        """Il piano come l'utente l'ha approvato eseguendolo: passi con descrizione, tool e argomenti (con i segnaposto)."""
        lines = []
        for step in self.steps:
            args = json.dumps(step.get("args") or {}, ensure_ascii=False, default=str)
            lines.append(f"{step.get('id', '?')}. {step.get('description', '')} — {step.get('tool', '')}({args})")
        return "\n".join(lines)

    def _review_context(self) -> auto_review.ReviewContext:
        """Per il revisore della modalità auto: la richiesta, la conversazione e il piano che l'utente ha approvato.
        L'etichetta della richiesta e del piano è quella del turno (il piano l'ha scritto il modello con quel contesto).
        Una richiesta inoltrata da un canale non è dell'utente (`request_trusted`)."""
        choice = self.meta.get("request_choice")
        return auto_review.ReviewContext(
            turn_id=self.review_turn, run_id=self.meta.get("task_id"), request=self.task,
            conversation_id=self.meta.get("context_thread_id") or self.thread_id, plan=self._plan_text(),
            provider=self.meta.get("provider"), model=self.model, request_tag=self.tag,
            request_trusted=not self.meta.get("request_forwarded") and not (choice or {}).get("untrusted"),
            request_chosen=bool(choice))

    def _provenance(self) -> Provenance:
        """La provenienza degli argomenti di un passo (revisione di W15, S1): i segnaposto si riempiono con i risultati
        dei passi già eseguiti, che non sono dell'utente; sono dell'utente la richiesta e il piano che ha approvato.
        Una richiesta inoltrata da un canale l'ha scritta qualcun altro: è non attendibile, e con lei il piano che esegue
        (l'ha fatto partire quel messaggio, non l'utente)."""
        results = tuple((e.tool_name, json.dumps(blocks.for_model(e.result), ensure_ascii=False, default=str))
                        for e in self.execution_log if e.result is not None)
        choice = self.meta.get("request_choice")
        if choice:
            # Un pulsante non è una richiesta scritta dall'utente, e il piano che fa partire non l'ha approvato lui
            picked = ((choices.ORIGIN, self.task),) if choice.get("untrusted") else ()
            return Provenance(untrusted=(*results, *picked), trusted=())
        if self.meta.get("request_forwarded"):
            return Provenance(untrusted=(*results, (flows.FORWARDED_REASON, self.task)), trusted=())
        return Provenance(untrusted=results, trusted=(self.task, self._plan_text()))

    def _record_notes(self) -> None:
        """Le note arrivate per il task: registrate come non applicate, con la loro etichetta nel turno."""
        task_id = self.meta.get("task_id")
        if not task_id:
            return
        from app.tasks import store as task_store
        try:
            notes = task_store.take_notes(task_id, applied=False)
        except Exception as e:
            logger.warning(f"Note del task '{task_id}' non lette: {e}")
            return
        for note in notes:
            self.tag = flows.join(self.tag, note.get("tag"))
            self.unapplied_notes.append(note["text"])

    def _record_undone(self, log_entry: ExecutionLog) -> None:
        """Gli effetti del passo annullati dal rollback: l'evento `revert` del task per ciascuno."""
        task_id = self.meta.get("task_id")
        if not task_id:
            return
        from app.tasks import store as task_store
        for event_id in log_entry.undone_effects:
            task_store.add_event(task_id, "revert", {"tool": log_entry.tool_name, "ok": True, "error": None,
                                                     "effect": event_id, "by": "rollback"})

    def _summary(self, step: Dict[str, Any], log_entry: "ExecutionLog") -> str:
        return step_summary(log_entry.tool_name, log_entry.args, description=step.get("description"), tag=self.tag)

    def _resolve_args(self, args: Any) -> Dict[str, Any]:
        resolved = {}
        if isinstance(args, dict):
            for k, v in args.items():
                if isinstance(v, str):
                    val_str = v
                    for var_k, var_v in self.context_vars.items():
                        placeholder = f"{{{{{var_k}}}}}"
                        if placeholder in val_str:
                            val_str = val_str.replace(placeholder, str(var_v))
                    resolved[k] = val_str
                else:
                    resolved[k] = v
        return resolved

    def _record_result(self, step: Dict[str, Any], log_entry: ExecutionLog, result: Any) -> bool:
        """Registra il risultato del passo; False se il passo è fallito."""
        step_id, desc, tool_name = step.get("id", 1), step.get("description", ""), log_entry.tool_name
        log_entry.result = result
        log_entry.timestamp_end = datetime.now(UTC)
        logger.info(f"Step {step_id} completato: {blocks.for_model(result)}")

        if isinstance(result, dict) and "error" in result:
            self.has_error = True
            log_entry.error = result["error"]
            self.exec_lines.append(f"{step_id}. ❌ `{desc}` — Tool `{tool_name}` fallito: `{result['error']}`")
            return False

        if self.tag.untrusted or self.meta.get("request_forwarded"):
            blocks.mark_untrusted(result)
        self.tag = flows.join(self.tag, flows.result_tag(tool_name, log_entry.args, result))
        output_var = step.get("output_var")
        if output_var:
            extracted_val = extract_output_var(result, output_var, step_id)
            if extracted_val is not None:
                self.context_vars[output_var] = extracted_val

        args_str = json.dumps(log_entry.args, ensure_ascii=False) if log_entry.args else "{}"
        self.exec_lines.append(f"{step_id}. ✅ `{desc}` — `{tool_name}`({args_str}) → *OK*")
        return True

    def _suspend(self, step: Dict[str, Any], guard: Dict[str, Any]) -> Dict[str, Any]:
        """Il passo chiede conferma: salva lo stato del piano e chiude il turno in attesa della decisione."""
        turn_checkpoints.save(guard["request_id"], "plan", self._checkpoint())
        log = self.execution_log[-1]
        emit_approval(log.tool_name, log.args, guard.get("message"), guard)
        self.exec_lines.append(f"{step.get('id', 1)}. ⏸️ `{step.get('description', '')}` — In attesa di approvazione: "
                               f"`{guard.get('risk_reason')}`")
        approval = {
            "approval_required": True,
            "request_id": guard["request_id"],
            "approval_prompt": guard.get("message"),
            "command_preview": guard.get("command_preview"),
            "command_prefix": guard.get("command_prefix"),
            "risk_reason": guard.get("risk_reason"),
            "expires_at": guard.get("expires_at"),
            "auto_review": guard.get("auto_review"),
            "question": question(log.tool_name, log.args, guard.get("command_preview")),
        }
        log_dicts = [log.to_dict() for log in self.execution_log]
        log_dicts[-1].update(approval)
        answer = "\n".join(self.exec_lines)
        return {"plan": {"mode": "act", "tool_needed": True, "direct_answer": answer, "execution_log": log_dicts},
                "plan_structure": {**self.plan_struct, "nodes": self._nodes()}, "execution_trace": log_dicts, "final_response": answer,
                "tag": self.tag.to_dict(), **approval}

    def advance(self) -> Dict[str, Any]:
        """Esegue i passi dall'indice corrente fino alla fine, al primo errore o a una richiesta di approvazione."""
        while self.index < len(self.steps):
            # Prima dell'eventuale attesa di una pausa: il passo appena finito si vede finito
            self._publish_plan()
            step = self.steps[self.index]
            step_id, desc, tool_name = step.get("id", 1), step.get("description", ""), step.get("tool", "")
            if _session_stopped():
                # Fermare non è annullare: i passi già eseguiti restano, e il riepilogo lo dice (TASKS_DESIGN 5.5)
                self.stopped = True
                self.exec_lines.append(f"{step_id}. ⏹️ `{desc}` — Non eseguito: piano interrotto dall'utente")
                break
            self._record_notes()
            logger.info(f"Esecuzione step {step_id} (dipende da: {step.get('depends_on')}): {tool_name}")
            resolved_args = self._resolve_args(step.get("args", {}))

            # Log entry creata PRIMA dell'esecuzione (Write-Ahead Logging / WAL)
            log_entry = ExecutionLog(step, tool_name, resolved_args)
            self.execution_log.append(log_entry)
            self._publish_plan()
            summary = self._summary(step, log_entry)
            emit_step("start", step_id, tool_name, summary, arguments=resolved_args, tag=self.tag)

            # Attraverso il ToolRegistryManager, come ogni altra chiamata: guardrail, approvazioni, controllo
            # dell'uscita dei dati e audit (prima il piano chiamava il server MCP direttamente, senza audit)
            try:
                auto_review.take_auto_approved()
                with tool_catalog.collect_effects() as collected:
                    result = get_registry_manager().execute_tool(
                        tool_name, resolved_args, get_mode_policy("act").allowed_registries, thread_id=self.thread_id,
                        mode="plan", security_mode=self.security_mode, task=self.task, tag=self.tag,
                        provenance=self._provenance(), review=self._review_context())
                _keep_effects(log_entry, collected)
                log_entry.auto_approved = auto_review.take_auto_approved()
                if isinstance(result, dict) and result.get("approval_required"):
                    return self._suspend(step, result)
                if isinstance(result, dict) and result.get("blocked_by_guardrail"):
                    self.has_error = True
                    log_entry.error = result.get("error")
                    self.exec_lines.append(f"{step_id}. ⛔ `{desc}` — Bloccato dal guardrail di sicurezza: `{result.get('error')}`")
                    emit_step("end", step_id, tool_name, summary, ok=False, arguments=resolved_args, result=result,
                              tag=self.tag, result_tag=_result_tag(tool_name, resolved_args, result))
                    break
                ok = self._record_result(step, log_entry, result)
                emit_step("end", step_id, tool_name, summary, ok=ok, arguments=resolved_args, result=result,
                          tag=self.tag, result_tag=_result_tag(tool_name, resolved_args, result))
                if not ok:
                    break
            except Exception as e:
                self.has_error = True
                log_entry.error = str(e)
                log_entry.timestamp_end = datetime.now(UTC)
                logger.error(f"Step {step_id} fallito con eccezione: {e}")
                self.exec_lines.append(f"{step_id}. ❌ `{desc}` — Errore di chiamata tool `{tool_name}`: `{e}`")
                emit_step("end", step_id, tool_name, summary, ok=False, arguments=resolved_args, tag=self.tag)
                break
            self.index += 1
        return self._finish()

    def resume(self, request_id: str, approved: bool) -> Dict[str, Any]:
        """Riprende dal passo in attesa: approvato lo esegue e prosegue, rifiutato annulla i passi già eseguiti."""
        step, log_entry = self.steps[self.index], self.execution_log[-1]
        step_id, desc = step.get("id", 1), step.get("description", "")
        self.exec_lines = [line for line in self.exec_lines if "⏸️" not in line]
        self._publish_plan()

        summary = self._summary(step, log_entry)
        log_entry.user_decision = approvals.user_decision(request_id, approved)
        if not approved:
            emit_step("end", step_id, log_entry.tool_name, summary, ok=False, arguments=log_entry.args, tag=self.tag)
            self.has_error = True
            log_entry.error = "Rifiutato dall'utente"
            log_entry.timestamp_end = datetime.now(UTC)
            self.exec_lines.append(f"{step_id}. 🛑 `{desc}` — Rifiutato dall'utente")
            return self._finish()

        request = approvals.approved_request_for(request_id, log_entry.tool_name, log_entry.args, self.thread_id, "plan")
        auto_review.take_auto_approved()
        with tool_catalog.collect_effects() as collected:
            result = get_registry_manager().execute_tool(
                log_entry.tool_name, log_entry.args, get_mode_policy("act").allowed_registries, thread_id=self.thread_id,
                mode="plan", security_mode=self.security_mode, task=self.task, approved_request=request, tag=self.tag,
                provenance=self._provenance(), review=self._review_context())
        _keep_effects(log_entry, collected)
        log_entry.auto_approved = auto_review.take_auto_approved()
        if isinstance(result, dict) and result.get("approval_required"):
            return self._suspend(step, result)
        ok = self._record_result(step, log_entry, result)
        emit_step("end", step_id, log_entry.tool_name, summary, ok=ok, arguments=log_entry.args, result=result,
                  tag=self.tag, result_tag=_result_tag(log_entry.tool_name, log_entry.args, result))
        if ok:
            self.index += 1
            return self.advance()
        return self._finish()

    def _finish(self) -> Dict[str, Any]:
        """Rollback dichiarativo in ordine inverso se un passo è fallito (LIFO Undo Stack), poi l'esito del piano."""
        self._publish_plan()
        # Fermare non è annullare, anche quando il passo interrotto è fallito: nessuna compensazione né piano di rollback
        stopped = turn_stopped()
        if self.has_error and self.execution_log and not stopped:
            self.exec_lines.append("\n### 🔄 Rollback parziale degli step eseguiti:\n")
            tools_catalog = get_tool_catalog()

            def compensate(tool: str, args: Dict[str, Any]) -> Any:
                return get_registry_manager().execute_tool(
                    tool, args, get_mode_policy("act").allowed_registries, thread_id=self.thread_id, mode="plan",
                    security_mode=self.security_mode, task=f"Rollback: {self.task}", tag=self.tag, compensation=True)

            for log_entry in reversed(self.execution_log):
                if not log_entry.error:  # Rollback solo degli step eseguiti con successo
                    success = execute_rollback_for_step(log_entry, tools_catalog, compensate)
                    step_id = log_entry.step.get("id")
                    if success:
                        self.exec_lines.append(f"  ✅ Rollback step {step_id}: `{log_entry.tool_name}`")
                    else:
                        self.exec_lines.append(f"  ❌ Rollback FALLITO/SKIPPATO step {step_id}: `{log_entry.tool_name}` — {log_entry.rollback_error}")
                    self._record_undone(log_entry)
                    self._publish_plan()

            # Se alcuni rollback dichiarativi falliscono o non sono reversibili, attiva LLM Rollback Planning
            failed_rollbacks = [e for e in self.execution_log if not e.rollback_executed and not e.error]
            if failed_rollbacks:
                self.exec_lines.append("\n### 🤖 LLM-based Rollback Planning:\n")
                error_ctx = "Step non reversibili o rollback dichiarativo non completato"
                llm_plan = generate_rollback_plan_with_llm(self.execution_log, self.task, error_ctx, model=self.model, tag=self.tag)
                if llm_plan:
                    self.exec_lines.append(f"```\n{llm_plan}\n```")
                    self.exec_lines.append("\n⚠️ **Piano LLM generato: esegui manualmente i passaggi sopra se necessario.**")

            self.exec_lines.append("\n⚠️ **Rollback parziale completato. Verifica dello stato raccomandata.**")

        if self.stopped or (stopped and self.has_error):
            done = sum(1 for e in self.execution_log if not e.error)
            kept = "Il passo già eseguito resta com'è." if done == 1 else f"I {done} passi già eseguiti restano come sono." if done else ""
            self.exec_lines.append(f"\n⏹️ **Piano interrotto dall'utente.** {kept}".rstrip())
        elif not self.has_error:
            self.exec_lines.append("\n🎉 **Tutti i passaggi del piano sono stati eseguiti con successo!**")
        self._record_notes()
        if self.unapplied_notes:
            self.exec_lines.append(f"\n**{UNAPPLIED_NOTES}**\n" + "\n".join(f"- {n}" for n in self.unapplied_notes))

        ans = "\n".join(self.exec_lines)
        log_dicts = [log.to_dict() for log in self.execution_log]
        plan = {"mode": "act", "tool_needed": True, "direct_answer": ans, "execution_log": log_dicts}
        return {"plan": plan, "plan_structure": {**self.plan_struct, "nodes": self._nodes()}, "execution_trace": log_dicts, "final_response": ans,
                "tag": self.tag.to_dict()}


def execute_plan(
    plan_struct: Dict[str, Any],
    *,
    task: str,
    thread_id: Optional[str],
    security_mode: str,
    model: Optional[str],
    meta: Optional[Dict[str, Any]] = None,
    tag: Any = None,
) -> Dict[str, Any]:
    """Esegue in sequenza gli step di plan_struct sui tool MetaMCP: al primo errore annulla gli step completati, a una richiesta
    di approvazione si sospende (`resume_plan`). `tag`: sensibilità del turno (app.security.flows)."""
    return _PlanRun(plan_struct, task, thread_id, security_mode, model, meta, tag).advance()


def resume_plan(state: Dict[str, Any], request_id: str, approved: bool) -> Dict[str, Any]:
    """Riprende il piano sospeso su `request_id`, con lo stato salvato da `_PlanRun`."""
    return _PlanRun.restore(state).resume(request_id, approved)
