"""Il hub dei canali: registra i canali, li avvia con l'applicazione e porta un messaggio in arrivo fino alla risposta.

Ogni messaggio che esce verso un canale è un'uscita di dati (design 4.3): prima di consegnare la risposta si applica
`can_flow(sensibilità della risposta, destinazione del canale)`, e ogni consegna finisce nell'audit con destinazione
`channel:<id>`, etichetta ed esito, dove la vista delle uscite di dati della Web UI la legge.

Il hub è l'unico posto che conosce i canali: i task (`notify`, `ask_approval`) e il runner delle automazioni
(`notify` verso l'utente del canale) passano da qui. I pulsanti tornano come `callback`: `reveal:<token>` (C0),
`task:<azione>:<task_id>` e `approval:<once|chat|deny>:<request_id>` (T2_CONTRACT, punti 2 e 3; il ritorno indietro,
`task:revert` e `task:revert_yes`, T3_CONTRACT punto 3) e `project:<token>` e `projgo:<token>` (i progetti,
T7_1_CONTRACT 3.6, in `channels.project_menu`). Un pulsante vale solo
nella chat a cui il hub l'ha mandato: il task deve essere nato lì, la richiesta deve essere stata mandata lì
(`channels.messages`). Ogni testo del bot è fisso (`render.literal`) o è contenuto passato dal controllo.

A una nota vocale la risposta consegnata come testo segue anche a voce (`_say`), se il canale lo sa fare: stessa
decisione, stessa etichetta, una seconda riga nell'audit. Ciò che è trattenuto o negato non si legge mai.
"""
import json
import logging
import queue
import re
import secrets
import threading
import time
from dataclasses import dataclass
from typing import Any, Dict, FrozenSet, List, Optional, Tuple

from fastapi import HTTPException

from app.agent.stream_session import StreamSession, get_session
from app.api import agent_runner
from app.channels import messages, project_menu, render, speech, threads, user_chat, voice
from app.channels.base import Action, Channel, InboundMessage, OutgoingMessage
from app.connectors import guard as things_guard
from app.core import runtime_settings
from app.llm import gpu_reservation
from app.memory import thread_store
from app.notes import service as notes
from app.security import approvals, audit_log, auto_review, detectors, flows
from app.security.flows import Label, Tag
from app.tasks import store as task_store

logger = logging.getLogger("channels")

# Esiti registrati nell'audit: gli stessi della vista delle uscite (`ask` = chiesta conferma, `approved` = confermata,
# `memory_not_disclosed` = fermata solo da parti verificabili che il modello locale dice non rivelate, design 9.9;
# `permitted` = privata solo per le immagini mandate in quella chat)
ALLOW, ASK, APPROVED, DENY, VERIFIED = "allow", "ask", "approved", "deny", "memory_not_disclosed"
PERMITTED = "permitted"
EXIT_TOOL_NAME = "channel_delivery"

# Una risposta oltre il livello del canale resta sul server per questo tempo, in attesa che l'utente scelga "Mostra qui"
REVEAL_TTL_SECONDS = 600
MAX_PENDING = 100

_COMMAND = re.compile(r"^/(nuova|new|clear|stop|link|task|projects)(?:@\w+)?$", re.IGNORECASE)
# Un testo scritto che comincia come un comando (`/nome`, anche con altro dopo) e non lo è: si risponde con l'elenco invece
# di mandarlo al modello. Un percorso (`/etc/hosts`) non ci sta
_COMMAND_SHAPE = re.compile(r"^/[A-Za-z0-9_]+(?:@\w+)?(?:\s|$)")
# L'elenco per il saluto del canale e per un comando sconosciuto
COMMANDS_HELP = ("/nuova (anche /new e /clear) apre una conversazione nuova\n"
                 "/stop ferma il turno in corso\n"
                 "/link dà il link alla conversazione nell'app\n"
                 "/note <testo> salva un appunto\n"
                 "/task elenca i task attivi; rispondi a un messaggio di un task per aggiungergli una nota\n"
                 "/projects mostra i progetti e li fa continuare da un agente")
UNKNOWN_COMMAND = f"Comando non riconosciuto. I comandi:\n{COMMANDS_HELP}"
# `/note <testo>` salva un appunto senza modello né turno; il testo può andare su più righe
_NOTE = re.compile(r"^/note(?:@\w+)?(?:\s+(.*))?$", re.DOTALL)
NOTE_USAGE = "Scrivi l'appunto dopo il comando: /note <testo>"

# Un'immagine arrivata da un canale: privata (una foto del telefono può mostrare documenti o persone, quindi la vede solo il
# modello locale) e non attendibile (può contenere testo scritto da altri)
IMAGE_REASON = "immagine da un canale"
# I motivi che un messaggio privato della stessa conversazione dà ai turni dopo (`flows.message_tag`)
HISTORY_REASONS = frozenset({"messaggio:user", "messaggio:assistant"})

# Un messaggio in coda aspetta fino a tanto che il suo turno parta; poi il turno ha il suo timeout di risposta
QUEUE_WAIT_SECONDS = 30 * 60

# L'esito di un task che il canale non può ricevere: solo l'avviso, con il link alla conversazione
TASK_DONE_NOTICE = "Il task è finito: il risultato è nell'app."

# Una risposta vuota non porta nulla fuori: non si nega mai (W12, punto 3), si dice che non c'è niente da mostrare
GPU_BUSY = ("🎮 Un gioco occupa la GPU: finché dura risponde un modello cloud ({provider}). Non può usare dati privati e ha un costo.")
EMPTY_ANSWER = "Nessuna risposta da mostrare: i dettagli sono nell'app."

# Un pulsante che non vale più (o che non è di questa chat)
GONE = "Non più disponibile: apri l'app."

# I task dal canale (T2_CONTRACT, punto 2)
TASK_PREFIX = "task:"
TASK_FINISHED = "Il task è già finito."
NOTE_ADDED = "Nota aggiunta al task."
NOTE_TOO_LONG = "La nota è troppo lunga: al massimo 2000 caratteri."
NOTE_LATE = "Il task era già finito: lo tratto come un messaggio nuovo."
CANCEL_QUESTION = "Annullo il task? Ciò che ha già fatto resta."
CANCELING = "Annullo il task."
KEEP_GOING = "Il task continua."
TASK_PAUSED = "Task in pausa."
TASK_RESUMED = "Task ripreso."
NOT_WORKING = "Il task non sta lavorando: la pausa vale solo mentre lavora."
NOT_PAUSED = "Il task non è in pausa."
NOT_PAUSABLE = "Questo task gira su un agente esterno: non si mette in pausa, si può solo annullare."
NO_TASKS = "Nessun task attivo in questa chat."
# Il ritorno indietro (T3_CONTRACT, punto 3): sulla notifica di fine task con effetti reversibili, conferma in due tocchi
REVERT_BUTTON = "Annulla le modifiche"
REVERT_QUESTION = "Annullo le {n} modifiche del task? Quelle senza un'inversa restano: te le elenco."
REVERTING = "Annullo le modifiche del task."
REVERT_KEPT = "Le modifiche restano."
_REVERT_REFUSED = {"task_active": "Il task è ancora attivo: le modifiche si annullano quando è finito.",
                   "already_reverted": "Le modifiche del task sono già state annullate.",
                   "nothing_to_revert": "Il task non ha modifiche da annullare."}
REQUEST_HIDDEN = "(richiesta non mostrata qui)"
REQUEST_PREVIEW = 80
# Il tocco su un comando che il task nel suo stato non accetta: un testo per ogni codice del 409
_TASK_COMMAND_ANSWER = {"task_finished": TASK_FINISHED, "not_working": NOT_WORKING, "not_paused": NOT_PAUSED,
                        "not_pausable": NOT_PAUSABLE}
_TASK_STATUS = {"submitted": "in coda", "working": "al lavoro", "paused": "in pausa",
                "input_required": "aspetta un'approvazione"}

# Le approvazioni dal canale (C2, T2_CONTRACT punto 3). "Sempre" resta nella Web UI
APPROVAL_PREFIX = "approval:"
_APPROVAL_ACTIONS = {"once": "approve", "chat": "approve_thread", "deny": "deny"}
_APPROVAL_DONE = {"once": "Approvata.", "chat": "Approvata per questa chat.", "deny": "Rifiutata."}
APPROVAL_WITHHELD = "Serve una conferma: apri l'app."
APPROVAL_EXPIRED = "Richiesta scaduta."
APPROVAL_CLOSED = "Richiesta già decisa."
APPROVAL_BUSY = "La chat ha un altro turno in corso: riprova quando finisce."
PREVIEW_LIMIT = 300
THING_LIMIT = 1200


# Il livello come aggettivo di "dati", per gli avvisi
_PLURAL = {Label.PUBLIC: "pubblici", Label.INTERNAL: "interni", Label.PRIVATE: "privati"}


@dataclass
class _Pending:
    """Una risposta trattenuta: sta solo in memoria (C0). Un riavvio del backend la perde e l'utente la apre nell'app."""
    channel: str
    chat_id: str
    thread_id: str
    text: str
    label: Label
    expires: float


class NotDelivered(Exception):
    """Un messaggio scelto dall'utente che non è partito. `code`: `not_connected`, `no_chat`, `not_allowed`, `not_sent`."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class ChannelHub:
    def __init__(self) -> None:
        self._channels: Dict[str, Channel] = {}
        self._pending: Dict[str, _Pending] = {}
        # Per chat, l'inizio della partita già annunciata (`_tell_gpu_is_busy`)
        self._told_busy: Dict[Tuple[str, str], Any] = {}
        self._lock = threading.Lock()  # risposte trattenute
        self._lifecycle = threading.RLock()
        self._started = False

    # --- registrazione e ciclo di vita ----------------------------------------------------------
    # Registrare, togliere, sostituire, avviare e fermare passano da `_lifecycle`: due salvataggi delle impostazioni
    # simultanei non lasciano due canali con lo stesso id in esecuzione. Chi legge (`get`, i messaggi in arrivo) non
    # prende il lock: vede il canale di prima o quello di dopo, mai uno a metà.

    def register(self, channel: Channel) -> None:
        with self._lifecycle:
            if channel.id in self._channels:
                raise ValueError(f"Canale già registrato: {channel.id}")
            self._channels[channel.id] = channel

    def get(self, channel_id: str) -> Optional[Channel]:
        return self._channels.get(channel_id)

    def unregister(self, channel_id: str) -> Optional[Channel]:
        """Ferma il canale e lo toglie; None se non c'era."""
        with self._lifecycle:
            channel = self._channels.pop(channel_id, None)
            if channel is not None:
                self._stop_one(channel)
            return channel

    def replace(self, channel: Channel) -> None:
        """Mette `channel` al posto di quello con lo stesso id: ferma il vecchio (se c'è), poi avvia il nuovo se il hub è
        già partito (altrimenti parte con il hub). Le impostazioni cambiate dalla UI arrivano così, senza riavvio."""
        with self._lifecycle:
            old = self._channels.get(channel.id)
            if old is not None and old is not channel:
                self._stop_one(old)
            self._channels[channel.id] = channel
            if self._started:
                self._start_one(channel)

    def start(self) -> None:
        """Avvia i canali registrati; senza canali non parte nulla. Un canale che non parte non ferma gli altri."""
        with self._lifecycle:
            self._started = True
            for channel in list(self._channels.values()):
                self._start_one(channel)

    def stop(self) -> None:
        with self._lifecycle:
            self._started = False
            for channel in reversed(list(self._channels.values())):
                self._stop_one(channel)

    def _start_one(self, channel: Channel) -> None:
        try:
            channel.start()
            logger.info(f"Canale '{channel.id}' avviato")
        except Exception as e:
            logger.error(f"Canale '{channel.id}' non avviato: {e}", exc_info=True)

    def _stop_one(self, channel: Channel) -> None:
        try:
            channel.stop()
        except Exception as e:
            logger.error(f"Canale '{channel.id}' non fermato: {e}", exc_info=True)

    # --- messaggi in arrivo --------------------------------------------------------------------

    def dispatch(self, message: InboundMessage) -> threading.Thread:
        """`handle_inbound` in un thread: un canale che riceve con un solo ciclo non deve restare fermo mentre il turno
        gira, altrimenti `/stop` non arriva mai."""
        worker = threading.Thread(target=self.handle_inbound, args=(message,), daemon=True)
        worker.start()
        return worker

    def handle_inbound(self, message: InboundMessage) -> None:
        """Porta un messaggio dall'utente alla risposta. Bloccante fino alla fine del turno (o al timeout)."""
        channel = self._channels.get(message.channel)
        if channel is None:
            logger.warning(f"Messaggio per un canale sconosciuto: {message.channel}")
            return
        try:
            self._handle(channel, message)
        except Exception as e:
            logger.error(f"Messaggio del canale '{channel.id}' non gestito: {e}", exc_info=True)

    def _handle(self, channel: Channel, message: InboundMessage) -> None:
        chat_id = message.chat_id
        text = (message.text or "").strip()
        # Un messaggio inoltrato è testo scritto da altri e il testo di un messaggio con immagini è la loro didascalia: non
        # sono mai comandi
        typed = not (message.forwarded or message.images)
        command = _COMMAND.match(text) if typed else None
        if command:
            self._command(channel, chat_id, command.group(1).lower())
            return
        note = _NOTE.match(text) if typed else None
        if note:
            self._save_note(channel, chat_id, note.group(1) or "")
            return
        if typed and _COMMAND_SHAPE.match(text):
            self._reply(channel, chat_id, UNKNOWN_COMMAND)
            return
        if not text and not message.images:
            return

        # Una nota a un task porta solo testo: con un'immagine il messaggio resta un turno, perché l'immagine non vada persa
        if message.reply_to and not message.forwarded and not message.images and text \
                and self._note_for_task(channel, chat_id, message.reply_to, text):
            return

        thread_id = threads.current_thread(channel.id, chat_id)
        try:
            submission = agent_runner.submit_turn(
                message.text, thread_id, images=list(message.images) or None, channel=channel.id, channel_chat=chat_id,
                extra_tag=_extra_tag(message), style_hint=channel.capabilities.style_hint)
        except HTTPException as e:
            if isinstance(e.detail, dict) and e.detail.get("code") == "queue_full":
                self._reply(channel, chat_id, "Troppi messaggi in coda: riprova tra poco.")
                return
            raise
        sess = submission.session
        if submission.queued is not None:
            queued = submission.queued
            self._reply(channel, chat_id, f"In coda (n. {queued.position}): rispondo appena finisce il turno in corso.")
            sess = queued.wait_started(QUEUE_WAIT_SECONDS)
            if sess is None:
                if not queued.removed:
                    self._notice(channel, chat_id, "Il turno in corso richiede più tempo: il messaggio resta in coda, "
                                 "la risposta la troverai nell'app.", thread_id)
                return
        self._answer(channel.id, chat_id, thread_id, sess, request=text, spoken=message.spoken)

    def _answer(self, channel_id: str, chat_id: str, thread_id: str, sess: StreamSession,
                request: Optional[str] = None, spoken: bool = False) -> None:
        """Aspetta la fine del turno e consegna la risposta (anche quella di un turno ripreso dopo un'approvazione).
        `request`: il messaggio dell'utente, per la verifica della risposta (ciò che l'utente ha scritto non conta come
        rivelato). `spoken`: il turno nasce da una nota vocale."""
        outcome, payload = _wait(sess, runtime_settings.get("channels", "reply_timeout_seconds"))
        # Le impostazioni possono aver sostituito il canale mentre il turno girava: si risponde con quello di adesso,
        # e con il suo livello; se il canale non c'è più, la risposta resta nell'app
        channel = self._channels.get(channel_id)
        if channel is None:
            logger.info(f"Canale '{channel_id}' tolto durante il turno: la risposta resta nell'app")
            return
        if outcome == "final":
            self._deliver_answer(channel, chat_id, thread_id, payload, request=request, spoken=spoken)
        elif outcome == "timeout":
            self._notice(channel, chat_id, "La risposta richiede più tempo: la troverai nell'app.", thread_id)
        elif outcome == "error":
            self._notice(channel, chat_id, "Il turno non è riuscito: i dettagli sono nell'app.", thread_id)
        # "stopped": l'utente ha già avuto la risposta di /stop

    def _note_for_task(self, channel: Channel, chat_id: str, reply_to: str, text: str) -> bool:
        """Un messaggio che risponde a un messaggio di un task è una nota per quel task. True se la nota è andata; se il
        task è finito il messaggio resta un turno normale, e il bot lo dice prima."""
        task_id = messages.task_for(channel.id, chat_id, reply_to)
        if task_id is None:
            return False
        from app.tasks.manager import TaskCommandError, get_manager
        task = task_store.get(task_id)
        if task is not None and task["origin_channel"] == channel.id and task["origin_chat"] == str(chat_id) \
                and task["status"] in task_store.ACTIVE:
            try:
                result = get_manager().add_note(task_id, text, source=channel.id)
                # Una nota che l'esecutore non riceve lo dice, con il motivo (T-4)
                self._reply(channel, chat_id, result.get("note_notice") or NOTE_ADDED)
                return True
            except ValueError:
                self._reply(channel, chat_id, NOTE_TOO_LONG)
                return True
            except TaskCommandError:
                pass  # finito intanto
        self._reply(channel, chat_id, NOTE_LATE)
        return False

    def _command(self, channel: Channel, chat_id: str, name: str) -> None:
        if name in ("nuova", "new", "clear"):
            threads.new_thread(channel.id, chat_id)
            self._reply(channel, chat_id, "Conversazione nuova aperta.")
        elif name == "stop":
            thread_id = threads.current_thread(channel.id, chat_id)
            if not agent_runner.stop_turn(thread_id):
                self._reply(channel, chat_id, "Nessun turno in corso.")
                return
            left = agent_runner.queued_count(thread_id)
            self._reply(channel, chat_id, ("Fermato. In coda resta 1 messaggio." if left == 1 else f"Fermato. In coda restano {left} messaggi.") if left else "Fermato.")
        elif name == "task":
            self._list_tasks(channel, chat_id)
        elif name == "projects":
            project_menu.list_projects(self, channel, chat_id)
        else:  # link
            link = self.thread_link(threads.current_thread(channel.id, chat_id))
            self._reply(channel, chat_id, link or "Nessun link configurato: imposta l'indirizzo della Web UI in Impostazioni > Canali (o WEB_UI_URL nel .env).")

    def _save_note(self, channel: Channel, chat_id: str, text: str) -> None:
        """La risposta non ripete l'appunto: non esce niente di ciò che l'utente ha scritto."""
        if not text.strip():
            self._reply(channel, chat_id, NOTE_USAGE)
            return
        try:
            _, created = notes.add_typed(text, origin=channel.id,
                                         thread_id=threads.current_thread(channel.id, chat_id))
        except notes.NoteError as e:
            self._reply(channel, chat_id, e.message)
            return
        self._reply(channel, chat_id, notes.SAVED if created else notes.ALREADY_THERE)

    # --- consegna: il controllo di sensibilità --------------------------------------------------

    def _deliver_answer(self, channel: Channel, chat_id: str, thread_id: str, final: Dict[str, Any],
                        request: Optional[str] = None, spoken: bool = False) -> None:
        """La risposta del turno, se il livello del canale la lascia passare. Una risposta vuota non porta nulla fuori:
        arriva l'avviso con il link, mai un rifiuto. Una risposta fermata solo da parti verificabili esce se il modello
        locale dice che non le rivela (`_not_disclosed`, design 9.9); altrimenti "Mostra qui" se l'utente può
        confermare, o l'avviso con il link alla conversazione. Mai scartata in silenzio."""
        if final.get("approval_required"):
            # L'anteprima passa il controllo con l'etichetta del turno in quel momento (C2)
            self._ask_approval(channel, chat_id, final.get("request_id"), final.get("sensitivity"), thread_id=thread_id,
                               request=request)
            return
        text = final.get("response") or ""
        tag = _tag(final.get("sensitivity"))
        empty = not text.strip()
        self._tell_gpu_is_busy(channel, chat_id, final)
        outcome = ALLOW if empty else self._may_deliver(channel, thread_id, tag, text, request)
        if outcome is not None:
            self._record(channel, thread_id, Label.PUBLIC if empty else tag.label, outcome, text)
            # Il turno ha creato un task: la risposta immediata porta i suoi pulsanti, e rispondere a lei è una nota
            task = task_store.get((final.get("task") or {}).get("task_id") or "")
            actions = _task_actions(task) if task and task["status"] in task_store.ACTIVE else []
            if empty:
                ids = self._notice(channel, chat_id, EMPTY_ANSWER, thread_id, actions=actions)
            else:
                ids = self._send_text(channel, chat_id, thread_id, text, actions)
            if task:
                messages.remember(channel.id, chat_id, ids, task["task_id"])
            if spoken and not empty:
                said = self._say(channel, chat_id, thread_id, text, tag, outcome, reply_to=ids[0] if ids else None)
                if task and said:
                    messages.remember(channel.id, chat_id, [said], task["task_id"])
        elif self._confirmable(channel, tag.label):
            token = self._hold(channel.id, chat_id, thread_id, text, tag.label)
            link = self.thread_link(thread_id)
            actions = [Action("reveal", "Mostra qui", token)]
            if link:
                actions.append(Action("open", "Apri nell'app", token))
            self._record(channel, thread_id, tag.label, ASK, text)
            notice = render.literal(f"La risposta contiene dati {_PLURAL.get(tag.label, tag.label.key)}.", channel.capabilities)
            self._deliver(channel, chat_id, OutgoingMessage([notice], actions, link))
        else:
            self._record(channel, thread_id, tag.label, DENY, text)
            what = "un segreto" if tag.label == Label.SECRET else f"dati {_PLURAL.get(tag.label, tag.label.key)}"
            self._notice(channel, chat_id, f"La risposta contiene {what}: la trovi nell'app.", thread_id)

    def _tell_gpu_is_busy(self, channel: Channel, chat_id: str, final: Dict[str, Any]) -> None:
        """Ha risposto un cloud perché un gioco occupa la GPU: si dice una volta per partita, non a ogni messaggio."""
        note = next((f for f in final.get("fallbacks") or [] if f.get("reason") == "gpu"), None)
        if note is None:
            return
        since = (gpu_reservation.current() or {}).get("since")
        key = (channel.id, str(chat_id))
        if self._told_busy.get(key, False) == since:
            return
        self._told_busy[key] = since
        self._reply(channel, chat_id, GPU_BUSY.format(provider=note.get("to")))

    def _say(self, channel: Channel, chat_id: str, thread_id: str, text: str, tag: Tag, outcome: str,
             reply_to: Optional[str]) -> Optional[str]:
        """La risposta appena consegnata come testo, anche a voce; restituisce l'id del messaggio vocale. È in più: se
        non si può o non riesce non si dice nulla all'utente, perché il testo c'è già, e non solleva mai."""
        try:
            caps = channel.capabilities
            if not (caps.voice and channel.voice_replies() and voice.can_speak()):
                return None
            if not 0 < len(speech.spoken_text(text)) <= voice.MAX_REPLY_CHARS:
                return None
            # Un testo arrivato solo in parte («La risposta continua nell'app») non si legge per intero
            if caps.max_messages is not None and len(render.render_chunks(text, caps)) > caps.max_messages:
                return None
            audio, seconds = voice.ogg(voice.speak(text, tag))
            self._record(channel, thread_id, tag.label, outcome, text, what="risposta vocale")
            return channel.deliver_voice(chat_id, audio, seconds, reply_to)
        except Exception as e:
            logger.warning(f"Risposta a voce sul canale '{channel.id}' non riuscita: {type(e).__name__}")
            return None

    def _may_deliver(self, channel: Channel, thread_id: Optional[str], tag: Tag, text: str, request: Optional[str]) -> Optional[str]:
        """L'esito con cui un testo può uscire verso il canale senza chiedere, o None. `thread_id`: la conversazione di
        questa chat da cui viene il testo (None se non ne ha una: una run)."""
        if flows.can_flow(tag, channel.destination()).allowed:
            return ALLOW
        if thread_id and _only_own_images(channel, thread_id, tag):
            return PERMITTED
        return VERIFIED if self._not_disclosed(channel, tag, text, request) else None

    def _not_disclosed(self, channel: Channel, tag: Tag, text: str, request: Optional[str]) -> bool:
        """Il testo che uscirebbe verso il canale è fermato solo da parti riservate di cui si conosce il testo, e il
        modello locale dice che non le contiene né le lascia dedurre (app.security.memory_disclosure, design 9.9).
        Senza provenienza un turno non attendibile non si verifica: si resta al rifiuto o alla conferma. Ogni errore
        vale "no"."""
        from app.security import memory_disclosure
        dest = channel.destination()
        try:
            return memory_disclosure.can_relax(tag, dest) and memory_disclosure.memory_not_disclosed(
                tag, dest, {"text": text}, request)
        except Exception as e:
            logger.warning(f"Verifica della risposta per il canale '{channel.id}' non riuscita: {e}")
            return False

    def notify(self, channel_id: str, chat_id: Optional[str], text: str, tag: Any, *, thread_id: Optional[str] = None,
               task_id: Optional[str] = None, run_id: Optional[str] = None, withheld: str = TASK_DONE_NOTICE,
               request: Optional[str] = None, link: Optional[str] = None) -> bool:
        """L'agente scrive per primo: l'esito di un task nato da questa chat (T1_CONTRACT, punto 7) o di una run (C3),
        con il controllo della risposta di un turno. Se il livello del canale non lo permette arriva solo `withheld`, con
        il link. `chat_id` None: la chat dell'utente del canale (`Channel.owner_chat`). `thread_id`: la conversazione del
        task (senza, quella attuale della chat); `run_id`: una run, con il link alle run al posto della conversazione, o a
        `link` (un avviso: `watches_link`).
        `task_id`: i messaggi mandati sono del task (rispondere a loro è una nota). `request`: la richiesta del task, per
        la verifica del testo (design 9.9). Un testo vuoto non porta nulla fuori: arriva `withheld`, registrato come
        consentito. False se il canale o la chat non ci sono."""
        channel = self._channels.get(channel_id)
        if channel is None:
            logger.info(f"Notifica per il canale '{channel_id}', che non c'è più: l'esito resta nell'app")
            return False
        chat_id = chat_id or channel.owner_chat()
        if not chat_id:
            logger.info(f"Notifica per il canale '{channel_id}' senza una chat a cui mandarla: l'esito resta nell'app")
            return False
        actions = []
        if run_id:
            link = link or self.runs_link()
            actions = [Action("open", "Apri nell'app")] if link else []
        elif thread_id is None:
            thread_id = threads.current_thread(channel_id, chat_id)
        # La fine di un task con modifiche reversibili porta il pulsante per annullarle
        revert = _revert_actions(task_id) if task_id else []
        # Senza etichetta non si presume `public`, come per le risposte
        note_tag = _tag(tag)
        audit_thread = thread_id or run_id
        outcome = self._may_deliver(channel, thread_id if task_id else None, note_tag, text, request) if text.strip() else None
        if not text.strip():
            self._record(channel, audit_thread, Label.PUBLIC, ALLOW, "")
            ids = self._notice(channel, chat_id, withheld, thread_id, link=link, actions=revert)
        elif outcome is not None:
            self._record(channel, audit_thread, note_tag.label, outcome, text)
            ids = self._send_text(channel, chat_id, thread_id, text, revert + actions, link=link)
        else:
            self._record(channel, audit_thread, note_tag.label, DENY, text)
            ids = self._notice(channel, chat_id, withheld, thread_id, link=link, actions=revert)
        if task_id:
            messages.remember(channel.id, chat_id, ids, task_id)
        return True

    def send_chosen(self, channel_id: str, text: str, label: Label, actions: List[Action], *, what: str,
                    recorded: bool = False) -> None:
        """Un messaggio che una persona ha scelto di mandare nella chat dell'utente del canale, e che vale per quella volta:
        come "Mostra qui", fino al livello che si può confermare e mai un segreto. Chi chiama garantisce la scelta: per ciò
        che l'agente manda da sé c'è `notify`. `recorded`: l'uscita è già nell'audit (l'approvazione di un tool). Solleva
        `NotDelivered`."""
        channel = self._channels.get(channel_id)
        if channel is None:
            raise NotDelivered("not_connected")
        chat_id = channel.owner_chat()
        if not chat_id:
            raise NotDelivered("no_chat")
        if not self._confirmable(channel, label):
            raise NotDelivered("not_allowed")
        if not recorded:
            self._record(channel, None, label, APPROVED, text, what=what)
        caps = channel.capabilities
        chunks = [render.literal(part, caps) for part in render.split_markdown(text, caps.max_message_length)]
        try:
            self._deliver(channel, chat_id, OutgoingMessage(chunks, actions, stacked=True))
        except Exception as e:
            logger.warning(f"Messaggio sul canale '{channel.id}' non consegnato: {type(e).__name__}")
            # Un bot non può scrivere per primo a chi non lo ha mai aperto, o lo ha bloccato
            unknown = getattr(e, "code", None) == 403 or "chat not found" in str(e).lower()
            raise NotDelivered("no_chat" if unknown else "not_sent") from None

    # --- approvazioni (C2) ------------------------------------------------------------------------

    def ask_approval(self, channel_id: str, chat_id: Optional[str], request_id: str, tag: Any, *,
                     thread_id: Optional[str] = None, task_id: Optional[str] = None, run_id: Optional[str] = None,
                     details: Optional[Dict[str, Any]] = None, request: Optional[str] = None) -> bool:
        """Una richiesta di approvazione nata da un turno o da un task di questa chat, o da una run (`run_id`, verso la
        chat dell'utente del canale se `chat_id` è None). `details`: tool, argomenti, anteprima e motivo, se chi chiama li
        ha già (le run); altrimenti si leggono dalla richiesta. False se il canale o la chat non ci sono."""
        channel = self._channels.get(channel_id)
        if channel is None:
            logger.info(f"Approvazione per il canale '{channel_id}', che non c'è più: la richiesta resta nell'app")
            return False
        chat_id = chat_id or channel.owner_chat()
        if not chat_id:
            return False
        self._ask_approval(channel, chat_id, request_id, tag, thread_id=thread_id, task_id=task_id, run_id=run_id,
                           details=details, request=request)
        return True

    def _ask_approval(self, channel: Channel, chat_id: str, request_id: Optional[str], tag: Any, *,
                      thread_id: Optional[str] = None, task_id: Optional[str] = None, run_id: Optional[str] = None,
                      details: Optional[Dict[str, Any]] = None, request: Optional[str] = None) -> None:
        """Il messaggio con il tool, l'anteprima accorciata degli argomenti, il motivo e i pulsanti Approva, Per questa
        chat (non per le run, né per una richiesta che vale una volta sola) e Rifiuta. L'anteprima è un'uscita: se il
        livello del canale non la lascia partire, e il modello locale non dice che non rivela le parti riservate del turno
        (design 9.9), solo "Serve una conferma" con il link e nessun pulsante di risposta."""
        link = self.runs_link() if run_id else (self.thread_link(thread_id) if thread_id else None)
        details = details or (_approval_details(request_id) if request_id else None)
        approval_tag = _tag(tag)
        caps = channel.capabilities
        audit_thread = thread_id or run_id or ""
        text = _approval_text(details) if details is not None else ""
        outcome = None
        if details is not None and caps.buttons:
            outcome = self._may_deliver(channel, None if run_id else thread_id, approval_tag, text, request)
        if outcome is None:
            self._record(channel, audit_thread, approval_tag.label, DENY, text)
            ids = self._notice(channel, chat_id, APPROVAL_WITHHELD, thread_id, link=link)
        else:
            self._record(channel, audit_thread, approval_tag.label, outcome, text)
            actions = [Action("callback", "Approva", f"{APPROVAL_PREFIX}once:{request_id}")]
            every_time = details.get("tool_name") in approvals.ALWAYS_ASK
            if not run_id and not every_time and not approvals.is_once(details.get("command_prefix")):
                # Una run non ha una chat: "per questa chat" non ha senso, e la risoluzione delle run non lo conosce
                actions.append(Action("callback", "Per questa chat", f"{APPROVAL_PREFIX}chat:{request_id}"))
            actions.append(Action("callback", "Rifiuta", f"{APPROVAL_PREFIX}deny:{request_id}"))
            ids = self._deliver(channel, chat_id, OutgoingMessage([render.literal(text, caps)], actions, link))
            messages.remember_approval(channel.id, chat_id, request_id)
        if task_id:
            messages.remember(channel.id, chat_id, ids, task_id)

    # --- pulsanti -----------------------------------------------------------------------------------

    def callback(self, channel_id: str, chat_id: str, user_id: str, data: str) -> Optional[str]:
        """Un pulsante premuto nella chat `chat_id` (il canale ha già controllato utente e chat). Restituisce il testo
        breve con cui il canale risponde al tocco, o None. `reveal:` resta a `reveal`."""
        channel = self._channels.get(channel_id)
        if channel is None:
            return GONE
        try:
            if data.startswith(TASK_PREFIX):
                return self._task_callback(channel, str(chat_id), data)
            if data.startswith(user_chat.REQUEST_PREFIX):
                return user_chat.decide(channel, str(chat_id), str(user_id), data)
            if data.startswith(APPROVAL_PREFIX):
                return self._approval_callback(channel, str(chat_id), str(user_id), data)
            if data.startswith(project_menu.SHOW_PREFIX):
                return project_menu.show(self, channel, str(chat_id), data[len(project_menu.SHOW_PREFIX):], GONE)
            if data.startswith(project_menu.GO_PREFIX):
                return project_menu.go(self, channel, str(chat_id), data[len(project_menu.GO_PREFIX):], GONE,
                                       _task_actions)
        except Exception as e:
            logger.error(f"Pulsante del canale '{channel_id}' non gestito: {e}", exc_info=True)
        return GONE

    def _task_callback(self, channel: Channel, chat_id: str, data: str) -> Optional[str]:
        from app.tasks.manager import TaskCommandError, get_manager

        parts = data.split(":")
        if len(parts) != 3:
            return GONE
        _, action, task_id = parts
        task = task_store.get(task_id)
        # Un task di un'altra chat (o di un altro canale) non si comanda da qui
        if task is None or task["origin_channel"] != channel.id or task["origin_chat"] != chat_id:
            return GONE
        if action in ("revert", "revert_yes", "revert_no"):
            return self._revert_callback(channel, chat_id, task_id, action)
        if task["status"] in task_store.FINISHED:
            return TASK_FINISHED
        manager = get_manager()
        try:
            if action == "pause":
                manager.pause(task_id)
                self._task_message(channel, chat_id, task_id, TASK_PAUSED)
                return None
            if action == "resume":
                manager.resume(task_id)
                self._task_message(channel, chat_id, task_id, TASK_RESUMED)
                return None
            if action == "cancel":
                ids = self._deliver(channel, chat_id, OutgoingMessage(
                    [render.literal(CANCEL_QUESTION, channel.capabilities)],
                    [Action("callback", "Sì, annulla", f"{TASK_PREFIX}cancel_yes:{task_id}"),
                     Action("callback", "No", f"{TASK_PREFIX}cancel_no:{task_id}")]))
                messages.remember(channel.id, chat_id, ids, task_id)
                return None
            if action == "cancel_yes":
                manager.cancel(task_id)
                return CANCELING
            if action == "cancel_no":
                return KEEP_GOING
        except TaskCommandError as e:
            return _TASK_COMMAND_ANSWER.get(e.code, GONE)
        return GONE

    def _revert_callback(self, channel: Channel, chat_id: str, task_id: str, action: str) -> Optional[str]:
        """Annulla le modifiche: il primo tocco chiede conferma con il numero di modifiche, "Sì, annulla" le annulla."""
        from app.tasks.manager import TaskCommandError, get_manager

        if action == "revert_no":
            return REVERT_KEPT
        manager = get_manager()
        try:
            if action == "revert":
                pending = manager.revert_check(task_id)
                question = REVERT_QUESTION.format(n=len(pending))
                # La conferma vale come approvazione delle inverse: elenca le modifiche, se il livello del canale lo permette
                task = task_store.get(task_id)
                tag = _tag(task["tag"]) if task else None
                if tag is not None and flows.can_flow(tag, channel.destination()).allowed:
                    lines = [f"- {(e['data'].get('summary') or e['data'].get('tool') or '')}" for e in pending[:8]]
                    more = [f"… e altre {len(pending) - 8}"] if len(pending) > 8 else []
                    question = question.replace("? ", "?\n" + "\n".join(lines + more) + "\n", 1)
                ids = self._deliver(channel, chat_id, OutgoingMessage(
                    [render.literal(question, channel.capabilities)],
                    [Action("callback", "Sì, annulla", f"{TASK_PREFIX}revert_yes:{task_id}"),
                     Action("callback", "No", f"{TASK_PREFIX}revert_no:{task_id}")]))
                messages.remember(channel.id, chat_id, ids, task_id)
                return None
            manager.revert(task_id)
            return REVERTING
        except TaskCommandError as e:
            return _REVERT_REFUSED.get(e.code, GONE)

    def _task_message(self, channel: Channel, chat_id: str, task_id: str, text: str) -> None:
        """Un messaggio di stato del task, con i pulsanti per lo stato di adesso."""
        task = task_store.get(task_id)
        ids = self._deliver(channel, chat_id, OutgoingMessage([render.literal(text, channel.capabilities)],
                                                              _task_actions(task) if task else []))
        messages.remember(channel.id, chat_id, ids, task_id)

    def _approval_callback(self, channel: Channel, chat_id: str, user_id: str, data: str) -> Optional[str]:
        """La stessa risoluzione della Web UI, con `resolved_by = "<canale>:<id utente>"`. Un turno di conversazione
        ripreso si segue fino alla risposta, consegnata come un turno normale; un task e una run mandano il loro esito."""
        from app.api.approval_resolution import resolve_request

        parts = data.split(":")
        if len(parts) != 3 or parts[1] not in _APPROVAL_ACTIONS:
            return GONE
        scope, request_id = parts[1], parts[2]
        if not messages.approval_sent(channel.id, chat_id, request_id):
            return GONE
        try:
            result = resolve_request(request_id, _APPROVAL_ACTIONS[scope], resolved_by=f"{channel.id}:{user_id}")
        except HTTPException as e:
            return _closed_answer(e)
        if result.get("resumed") and not result.get("task_id"):
            thread_id = result["thread_id"]
            sess = get_session(thread_id)
            if sess is not None:
                threading.Thread(target=self._answer, args=(channel.id, chat_id, thread_id, sess),
                                 name="channel-resumed-turn", daemon=True).start()
        elif result.get("response") and result.get("sensitivity"):
            # Una richiesta senza il turno salvato (dopo un riavvio): il tool è stato eseguito e la sintesi è pronta
            thread_id = threads.current_thread(channel.id, chat_id)
            threading.Thread(target=self._deliver_answer, args=(channel, chat_id, thread_id, result),
                             name="channel-approved-tool", daemon=True).start()
        return _APPROVAL_DONE[scope]

    # --- /task ------------------------------------------------------------------------------------

    def _list_tasks(self, channel: Channel, chat_id: str) -> None:
        """I task attivi della chat, dal più vecchio: la richiesta accorciata (se il livello lo permette) e lo stato,
        ciascuno con i suoi pulsanti."""
        tasks = [t for t in task_store.list_tasks("active")
                 if t["origin_channel"] == channel.id and t["origin_chat"] == str(chat_id)]
        if not tasks:
            self._reply(channel, chat_id, NO_TASKS)
            return
        for task in reversed(tasks):
            tag = _tag(task["tag"])
            allowed = flows.can_flow(tag, channel.destination()).allowed
            request = _shorten(task["request"], REQUEST_PREVIEW) if allowed else REQUEST_HIDDEN
            self._record(channel, task["thread_id"], tag.label, ALLOW if allowed else DENY, request)
            text = f"{request} — {_TASK_STATUS.get(task['status'], task['status'])}"
            ids = self._deliver(channel, chat_id, OutgoingMessage([render.literal(text, channel.capabilities)],
                                                                  _task_actions(task)))
            messages.remember(channel.id, chat_id, ids, task["task_id"])

    def _confirmable(self, channel: Channel, label: Label) -> bool:
        """Oltre il livello del canale, ma entro quello che l'utente può confermare (serve un modo di confermare)."""
        caps = channel.capabilities
        return (label < Label.SECRET and caps.buttons and caps.confirm_up_to is not None
                and label <= caps.confirm_up_to)

    def reveal(self, token: str, chat_id: Optional[str] = None) -> bool:
        """L'utente ha scelto "Mostra qui": consegna la risposta trattenuta. Vale una volta sola e fino alla scadenza;
        `chat_id` (se dato) deve essere la chat a cui era destinata. False se il token non c'è, è scaduto o è di un'altra chat."""
        with self._lock:
            pending = self._pending.get(token)
            if pending is None or (chat_id is not None and str(chat_id) != pending.chat_id):
                return False
            del self._pending[token]
            expired = pending.expires < time.monotonic()
        channel = self._channels.get(pending.channel)
        if channel is None:
            return False
        if expired:
            self._notice(channel, pending.chat_id, "La richiesta è scaduta: apri l'app.", pending.thread_id)
            return False
        if not self._confirmable(channel, pending.label):
            self._notice(channel, pending.chat_id, "Questa risposta non si può mostrare qui: apri l'app.", pending.thread_id)
            return False
        self._record(channel, pending.thread_id, pending.label, APPROVED, pending.text)
        self._send_text(channel, pending.chat_id, pending.thread_id, pending.text)
        return True

    def _hold(self, channel_id: str, chat_id: str, thread_id: str, text: str, label: Label) -> str:
        token = secrets.token_urlsafe(16)
        now = time.monotonic()
        with self._lock:
            for key in [k for k, p in self._pending.items() if p.expires < now]:
                del self._pending[key]
            while len(self._pending) >= MAX_PENDING:
                del self._pending[next(iter(self._pending))]
            self._pending[token] = _Pending(channel_id, str(chat_id), thread_id, text, label, now + REVEAL_TTL_SECONDS)
        return token

    # --- invio ----------------------------------------------------------------------------------

    def thread_link(self, thread_id: str) -> Optional[str]:
        base = self._web_ui()
        return f"{base}/c/{thread_id}" if base else None

    def runs_link(self) -> Optional[str]:
        """Le run delle automazioni nella Web UI."""
        base = self._web_ui()
        return f"{base}/automazioni" if base else None

    def watches_link(self) -> Optional[str]:
        """Gli avvisi nella Web UI."""
        base = self._web_ui()
        return f"{base}/automazioni?scheda=avvisi" if base else None

    def _web_ui(self) -> str:
        return (runtime_settings.get("channels", "web_ui_url") or "").strip().rstrip("/")

    def _record(self, channel: Channel, thread_id: Optional[str], label: Label, outcome: str, text: str,
                what: str = "risposta") -> None:
        """Ogni consegna è un'uscita di dati: destinazione, etichetta ed esito nell'audit (mai il testo della risposta)."""
        audit_log.log_tool_call(
            EXIT_TOOL_NAME, {"summary": f"{what} sul canale {channel.id} ({len(text)} caratteri)"},
            thread_id=thread_id, registry="channel", result={"outcome": outcome},
            flow={"label": label.key, "destination": channel.destination().id, "flow": outcome})

    def _send_text(self, channel: Channel, chat_id: str, thread_id: Optional[str], text: str,
                   actions: Optional[List[Action]] = None, link: Optional[str] = None) -> List[str]:
        """Il contenuto nel formato del canale, con le azioni sotto l'ultimo pezzo. `link`: quello dei pulsanti "Apri
        nell'app" (senza, la conversazione). Restituisce gli id dei messaggi mandati."""
        caps = channel.capabilities
        actions = list(actions or [])
        link = link or (self.thread_link(thread_id) if thread_id else None)
        chunks: List[str] = render.render_chunks(text, caps) or [render.literal("(risposta vuota)", caps)]
        if caps.max_messages is None or len(chunks) <= caps.max_messages:
            return self._deliver(channel, chat_id, OutgoingMessage(chunks, actions, link if actions else None))
        # Troppo lunga per la chat (design 4.3): l'inizio, poi l'avviso con il link alla conversazione
        rest = "La risposta continua nell'app." if link else "La risposta continua nell'app (nessun link configurato)."
        return self._deliver(channel, chat_id, OutgoingMessage(
            chunks[:caps.max_messages - 1] + [render.literal(rest, caps)],
            actions + ([Action("open", "Apri nell'app")] if link else []), link))

    def _notice(self, channel: Channel, chat_id: str, text: str, thread_id: Optional[str],
                link: Optional[str] = None, actions: Optional[List[Action]] = None) -> List[str]:
        """Un avviso con il link alla conversazione, o a `link` (senza nessuno dei due, se WEB_UI_URL è vuoto: lo dice).
        `actions`: i pulsanti prima di "Apri nell'app"."""
        link = link or (self.thread_link(thread_id) if thread_id else None)
        text = render.literal(text if link else f"{text} (nessun link configurato)", channel.capabilities)
        buttons = list(actions or []) + ([Action("open", "Apri nell'app")] if link else [])
        return self._deliver(channel, chat_id, OutgoingMessage([text], buttons, link))

    def _reply(self, channel: Channel, chat_id: str, text: str) -> None:
        self._deliver(channel, chat_id, OutgoingMessage([render.literal(text, channel.capabilities)]))

    def _deliver(self, channel: Channel, chat_id: str, message: OutgoingMessage) -> List[str]:
        if not channel.capabilities.buttons:
            message.actions = []
        return [str(m) for m in channel.deliver(chat_id, message) or []]


def _extra_tag(message: InboundMessage) -> Optional[Tag]:
    """Ciò che il canale sa del messaggio e che il turno non può dedurre dal testo."""
    tags = []
    if message.forwarded:
        tags.append(flows.tag_of(Label.PUBLIC, flows.FORWARDED_REASON, untrusted=True))
    if message.images:
        tags.append(flows.tag_of(Label.PRIVATE, IMAGE_REASON, untrusted=True))
    return flows.join(*tags) if tags else None


def _only_own_images(channel: Channel, thread_id: str, tag: Tag) -> bool:
    """Il testo è privato solo per le immagini che l'utente ha mandato in questa chat: il canale le ha già, e parlarne lì
    non è un'uscita nuova (decisione dell'utente del 24/12/2026). Verso ogni altra destinazione restano private.

    Un turno successivo è privato per i messaggi di prima: vale se ogni messaggio privato della conversazione lo è solo
    per quelle immagini. Un messaggio di cui non si sa il motivo, un riassunto o un altro dato privato: no. Sotto
    l'etichetta privata può esserci ancora qualcosa di interno, di cui il tag non dice nulla: serve un canale che lo riceva."""
    if channel.capabilities.clearance < Label.INTERNAL:
        return False
    why = _private_reasons(tag)
    if not why or not why <= HISTORY_REASONS | {IMAGE_REASON}:
        return False
    if why == {IMAGE_REASON}:
        return True
    try:
        history = thread_store.get_history(thread_id)
    except Exception as e:
        logger.warning(f"Conversazione '{thread_id}' non letta per il canale '{channel.id}': {e}")
        return False
    for message in history:
        user = message["role"] == "user"
        if Label.parse(message["sensitivity"], Label.PUBLIC if user else Label.PRIVATE) < Label.PRIVATE:
            continue
        why = _private_reasons(Tag.from_dict(message["tag"]))
        if not why or not why <= ({IMAGE_REASON} if user else HISTORY_REASONS | {IMAGE_REASON}):
            return False
    return True


def _private_reasons(tag: Tag) -> FrozenSet[str]:
    """Perché il tag è privato; vuoto se non lo è o se i motivi non si sanno tutti (l'elenco si ferma a `MAX_REASONS`)."""
    if tag.label != Label.PRIVATE or len(tag.reasons) >= flows.MAX_REASONS:
        return frozenset()
    return frozenset(r for r in tag.reasons if not r.startswith("untrusted:"))


def _tag(raw: Any) -> Tag:
    """L'etichetta di ciò che esce. Senza etichetta non si presume `public`: si tratta come `private`."""
    if isinstance(raw, Tag):
        return raw
    return Tag.from_dict(raw) if raw else flows.tag_of(Label.PRIVATE, "sensibilità non indicata")


def _shorten(text: str, limit: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def _task_actions(task: Dict[str, Any]) -> List[Action]:
    """Pausa e Annulla; con il task in pausa, Riprendi e Annulla. Un task per un esecutore esterno non si mette in pausa:
    solo Annulla."""
    task_id = task["task_id"]
    if task["executor"]:
        return [Action("callback", "Annulla", f"{TASK_PREFIX}cancel:{task_id}")]
    first = (Action("callback", "Riprendi", f"{TASK_PREFIX}resume:{task_id}") if task["status"] == task_store.PAUSED
             else Action("callback", "Pausa", f"{TASK_PREFIX}pause:{task_id}"))
    return [first, Action("callback", "Annulla", f"{TASK_PREFIX}cancel:{task_id}")]


def _revert_actions(task_id: str) -> List[Action]:
    """Il pulsante "Annulla le modifiche" per un task finito, non ancora annullato, con effetti reversibili."""
    task = task_store.get(task_id)
    if task is None or task["status"] not in task_store.FINISHED or task["reverted_at"]:
        return []
    if not task_store.pending_reversible(task_store.events(task_id)):
        return []
    return [Action("callback", REVERT_BUTTON, f"{TASK_PREFIX}revert:{task_id}")]


def _approval_details(request_id: str) -> Optional[Dict[str, Any]]:
    """Tool, argomenti, anteprima e motivo della richiesta (in memoria, o la riga salvata); None se non c'è."""
    req = approvals.get_approval_request(request_id)
    if req is not None:
        return {"tool_name": req.tool_name, "arguments": req.arguments, "command_preview": req.command_preview,
                "command_prefix": req.command_prefix, "risk_reason": req.risk_reason, "auto_review": req.auto_review}
    from app.automations.db import approvals as approvals_db
    try:
        row = approvals_db.get_automation_approval(request_id)
    except Exception as e:
        logger.warning(f"Richiesta '{request_id}' non letta: {e}")
        return None
    return row


def _approval_text(details: Dict[str, Any]) -> str:
    preview = details.get("command_preview") or json.dumps(details.get("arguments") or {}, ensure_ascii=False, default=str)
    is_thing = details.get("tool_name") == things_guard.ACT
    # Su cosa agisce e da dove viene la richiesta si leggono interi: chi approva da qui non vede altro
    limit = THING_LIMIT if is_thing else PREVIEW_LIMIT
    preview, _ = detectors.redact_secrets(_shorten(preview, limit))
    if is_thing:
        lines = [f"Serve una conferma. {preview}"]  # l'anteprima è già una frase: "Apri: Cancello (esterno)"
    else:
        lines = [f"Serve una conferma per {details.get('tool_name') or 'un tool'}.", f"Argomenti: {preview}"]
    if details.get("risk_reason"):
        lines.append(f"Motivo: {_shorten(details['risk_reason'], limit)}")
    auto = details.get("auto_review")
    if isinstance(auto, dict) and auto.get("reason"):
        reason, _ = detectors.redact_secrets(_shorten(str(auto["reason"]), PREVIEW_LIMIT))
        lines.append(auto_review.note({**auto, "reason": reason}))
    return "\n".join(lines)


def _closed_answer(error: HTTPException) -> str:
    """Il tocco su una richiesta che non si può più decidere."""
    detail = error.detail if isinstance(error.detail, dict) else {}
    if error.status_code == 410:
        return APPROVAL_EXPIRED
    if detail.get("code") in ("already_resolved", "task_not_waiting"):
        return APPROVAL_CLOSED
    if error.status_code == 409:
        return APPROVAL_BUSY
    return GONE


def _wait(sess: StreamSession, timeout: float):
    """Aspetta la fine del turno: ("final", risposta), ("error", testo), ("stopped", None) o ("timeout", None).

    Ci si iscrive alla sessione solo per essere svegliati; l'esito si legge dallo stato della sessione, che il turno ha
    già scritto se è finito prima dell'iscrizione."""
    inbox = sess.subscribe()
    deadline = time.monotonic() + timeout
    try:
        while True:
            if sess.is_stopped():
                return "stopped", None
            if sess.final_response is not None:
                return "final", sess.final_response
            if sess.error is not None:
                return "error", sess.error
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return "timeout", None
            try:
                item = inbox.get(timeout=min(0.25, remaining))
            except queue.Empty:
                continue
            if item is None and sess.final_response is None and sess.error is None and not sess.is_stopped():
                return "error", "Turno terminato senza risposta"
    finally:
        sess.unsubscribe(inbox)


_hub: Optional[ChannelHub] = None
_hub_lock = threading.Lock()


def get_hub() -> ChannelHub:
    """Il hub dell'applicazione. I canali configurati si registrano in `startup.start`, prima che il hub parta."""
    global _hub
    with _hub_lock:
        if _hub is None:
            _hub = ChannelHub()
        return _hub
