"""Telegram per chi non è l'amministratore (docs/users/U5_TELEGRAM_CONTRACT.md): i messaggi di un utente collegato e le sue
richieste, che l'amministratore decide dalla sua chat.

Un messaggio di un utente non passa da `ChannelHub.handle_inbound`: quella è la strada dell'amministratore, con task, progetti,
appunti e approvazioni. Qui c'è solo il turno di `guest_runner`, con il ruolo riletto a ogni messaggio."""
import logging
import re
import threading
from collections import Counter
from typing import Any, Dict, Mapping, Optional

from fastapi import HTTPException

from app.channels import messages, render
from app.channels.base import Action, OutgoingMessage
from app.security import flows
from app.security.flows import Tag
from app.users import store
from app.users.auth import Caller

logger = logging.getLogger("channels")

CHANNEL_ID = "telegram"
REQUEST_PREFIX = "ureq:"
_LINK = re.compile(r"/start ([A-Za-z0-9_-]{22})")
_COMMAND = re.compile(r"/(new|nuova|clear|stop|help|start)(?:@\w+)?", re.IGNORECASE)

ONLY_TEXT = "Qui leggo solo messaggi di testo."
HELP = ("Scrivimi e ti rispondo, con gli stessi limiti della tua pagina.\n"
        "/new comincia una conversazione nuova\n"
        "/stop ferma la risposta")
FAILED = "Non sono riuscito a rispondere: riprova."
NEW_CHAT = "Conversazione nuova."
STOPPED = "Fermato."
NOTHING_TO_STOP = "Nessuna risposta in corso."
ALREADY_LINKED = "Questo Telegram è già collegato. Per collegarlo a un altro utente, scollegalo prima dalla pagina di chi lo usa ora."
WITHHELD = "La risposta contiene dati riservati, che qui non mando: guarda nella tua pagina."
OUTCOME_WITHHELD = "C'è una risposta dell'amministratore a una tua richiesta: è nella tua pagina."
CLOSED = "Già decisa, o scaduta."
GONE = "Non più disponibile: apri l'app."
RUNNING = "Approvata: la eseguo."

# Chi ha un messaggio in partenza, e chi intanto ha chiesto di fermarlo: il turno non c'è ancora, `/stop` non lo troverebbe
_starting: Counter = Counter()
_stop_asked: set = set()
_starting_lock = threading.Lock()


def _channel() -> Optional[Any]:
    from app.channels.hub import get_hub
    return get_hub().get(CHANNEL_ID)


def available() -> bool:
    channel = _channel()
    return channel is not None and channel.running


def link(code: str) -> Optional[str]:
    """Il link che apre il bot con il codice, o None se il nome del bot non si legge."""
    channel = _channel()
    name = channel.username() if channel is not None else None
    return f"https://t.me/{name}?start={code}" if name else None


# --- I messaggi di un utente ---

def accept(telegram_id: str, text: Optional[str]) -> Optional[str]:
    """Il saluto se il messaggio è `/start <codice>` con un codice valido, altrimenti None: a uno sconosciuto non si dice
    nemmeno che il codice è sbagliato."""
    found = _LINK.fullmatch(text.strip()) if text else None
    user = store.redeem_link_code(found.group(1), telegram_id) if found else None
    return f"Ciao {user.name}, Telegram è collegato.\n\n{HELP}" if user is not None else None


def handle(channel: Any, telegram_id: str, chat_id: str, text: Optional[str], forwarded: bool = False) -> None:
    """Un messaggio di un Telegram collegato, fino alla risposta. `text` None: non è un testo. Un messaggio inoltrato non è un
    comando: le sue parole sono di un altro."""
    from app.api import guest_runner

    user = store.telegram_user(telegram_id)
    if user is None:
        return
    caller = Caller(user, telegram_id=telegram_id)
    text = (text or "").strip()
    command = None if forwarded else _COMMAND.fullmatch(text)
    if not text:
        return _say(channel, chat_id, ONLY_TEXT)
    if not command and text.lower().startswith("/start"):
        return _say(channel, chat_id, ALREADY_LINKED)  # un codice già usato o di un altro: mai al modello
    if command:
        name = command.group(1).lower()
        if name == "stop":
            return _say(channel, chat_id, STOPPED if _stop(caller.seat) else NOTHING_TO_STOP)
        if name in ("help", "start"):
            return _say(channel, chat_id, HELP)
        guest_runner.forget(caller.seat)
        store.set_telegram_chat(telegram_id, None)
        return _say(channel, chat_id, NEW_CHAT)
    try:
        sess = _start(caller, text)
    except HTTPException as e:
        return _say(channel, chat_id, str((e.detail or {}).get("message") or GONE))
    end = guest_runner.answer(sess)
    channel = _channel() or channel  # le impostazioni salvate intanto mettono un canale nuovo al suo posto
    if caller.revoked():
        return  # scollegato mentre rispondeva: quella chat non è più sua
    if sess.is_stopped() and not sess.halted:
        return  # l'ha fermata lui, e lo sa già
    if end["type"] == "error":
        return _say(channel, chat_id, end["error"])
    tag = (sess.final_response or {}).get("sensitivity")
    _deliver(channel, chat_id, end["response"]["response"], flows.join(tag) if tag else flows.tag_of("private", "senza etichetta"), WITHHELD)


def _stop(seat: str) -> bool:
    from app.api import guest_runner
    with _starting_lock:
        if waiting := _starting[seat] > 0:
            _stop_asked.add(seat)
    return guest_runner.stop(seat) or waiting


def _start(caller: Caller, text: str) -> Any:
    """Il turno; se `/stop` è arrivato mentre partiva, già fermato."""
    seat = caller.seat
    with _starting_lock:
        _starting[seat] += 1
    try:
        sess = _start_turn(caller, text)
    finally:
        with _starting_lock:
            _starting[seat] -= 1
            stop = seat in _stop_asked
            if not _starting[seat]:
                del _starting[seat]
                _stop_asked.discard(seat)
    if stop:
        sess.stop()
    return sess


def _start_turn(caller: Caller, text: str) -> Any:
    """Il turno, nella conversazione salvata in cui si stava parlando; se nel frattempo è stata eliminata, in una nuova."""
    from app.api import guest_runner

    chat = store.telegram_chat(caller.telegram_id) if caller.role.keep_days else None
    try:
        sess = guest_runner.start(caller, text, None, chat)
    except HTTPException as e:
        if chat is None or e.status_code != 404:
            raise
        sess = guest_runner.start(caller, text, None, None)
    if sess.guest_chat != chat:
        store.set_telegram_chat(caller.telegram_id, sess.guest_chat)
    return sess


# --- Consegna ---

def _say(channel: Any, chat_id: str, text: str) -> None:
    from app.channels.hub import get_hub
    get_hub()._reply(channel, chat_id, text)


def _deliver(channel: Any, chat_id: str, text: str, tag: Tag, withheld: str) -> None:
    """Un'uscita di dati come le altre: oltre il livello del canale arriva solo l'avviso, e nell'audit restano tutte e due."""
    from app.channels.hub import ALLOW, DENY, get_hub

    hub, allowed = get_hub(), flows.can_flow(tag, channel.destination()).allowed
    hub._record(channel, None, tag.label, ALLOW if allowed else DENY, text, what="risposta a un utente")
    if allowed:
        hub._send_text(channel, chat_id, None, text, link=hub._web_ui() or None)
    else:
        hub._notice(channel, chat_id, withheld, None, link=hub._web_ui() or None)


def tell_user(user_id: str, text: str, tag: Tag) -> None:
    channel, telegram_id = _channel(), store.telegram_of(user_id)
    if channel is not None and telegram_id is not None:
        _deliver(channel, telegram_id, text, tag, OUTCOME_WITHHELD)


# --- Le richieste all'amministratore ---

def _card(request: Mapping[str, Any]) -> str:
    return "\n\n".join(filter(None, (
        f"{request['user_name']} (ruolo «{request['role_label']}») chiede:", request["question"],
        request["warning"], f"Strumento: {request['tool']}\nTesto che viene da {request['user_name']}:\n{request['detail']}")))


def ask_admin(request: Dict[str, Any], tag: Tag) -> None:
    """La richiesta nella chat dell'amministratore: intera e con i pulsanti, o solo l'avviso."""
    from app.channels.hub import ALLOW, DENY, get_hub

    channel, hub = _channel(), get_hub()
    chat_id = channel.owner_chat() if channel is not None else None
    if not chat_id:
        return
    caps, text = channel.capabilities, _card(request)
    message = render.literal(text, caps)
    # Telegram conta come UTF-16: un'emoji vale due
    whole = caps.buttons and len(message.encode("utf-16-le")) // 2 <= caps.max_message_length and flows.can_flow(tag, channel.destination()).allowed
    hub._record(channel, None, tag.label, ALLOW if whole else DENY, text, what="richiesta di un utente")
    if whole:
        messages.remember_approval(channel.id, chat_id, request["id"])
        try:
            channel.deliver(chat_id, OutgoingMessage([message], [Action("callback", "Approva", f"{REQUEST_PREFIX}ok:{request['id']}"),
                                                                 Action("callback", "Rifiuta", f"{REQUEST_PREFIX}no:{request['id']}")]))
            return
        except Exception as e:
            logger.warning(f"Richiesta {request['id']} rifiutata da {channel.id}, si manda l'avviso: {type(e).__name__}")
    hub._notice(channel, chat_id, f"{request['user_name']} chiede qualcosa: apri l'app.", None, link=hub.runs_link())


def decide(channel: Any, chat_id: str, admin_id: str, data: str) -> str:
    """Un pulsante dell'amministratore (il canale ha già controllato chi è). Approvare esegue lo strumento: in un thread,
    perché Telegram aspetta la risposta al tocco per pochi secondi."""
    from app.users import requests

    _, choice, request_id = (data.split(":") + ["", ""])[:3]
    if choice not in ("ok", "no") or not messages.approval_sent(channel.id, chat_id, request_id):
        return GONE
    found = requests.get(request_id)
    if found is None or found["status"] != requests.PENDING:
        return CLOSED
    by = f"{channel.id}:{admin_id}"
    if choice == "no":
        return "Rifiutata." if requests.decide(request_id, False, by) else CLOSED

    def run() -> None:
        try:
            done = requests.decide(request_id, True, by)
            after = requests.get(request_id) if done else None
            _say(_channel() or channel, chat_id, f"{after['question']} {after['outcome']}" if after else CLOSED)
        except Exception as e:
            logger.error(f"Richiesta {request_id} approvata da {channel.id}, esito non detto: {type(e).__name__}")
    threading.Thread(target=run, daemon=True, name="user-request-approved").start()
    return RUNNING
