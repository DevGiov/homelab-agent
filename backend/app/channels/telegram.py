"""Il canale Telegram (docs/channels/CHANNELS_DESIGN.md): testo, note vocali e foto in arrivo, con long polling.

- **Ricezione**: un thread chiama `getUpdates` in attesa lunga (nessun webhook, nessuna porta aperta). L'offset conferma
  gli update già letti; un errore aspetta sempre di più (fino a un minuto); `stop` interrompe l'attesa, conferma quelli
  gestiti e chiude.
- **Chi può scrivere**: solo gli utenti di `TELEGRAM_ALLOWED_USERS`, solo in chat privata con il bot. Gli altri messaggi
  (e i pulsanti premuti da altri) si contano e si scartano senza leggerne il testo.
- **Foto** (o immagini mandate come file): si scaricano e si convertono nel thread del messaggio, come quelle di
  `POST /v1/upload`. Un album arriva come un update per foto: si raccoglie finché per `ALBUM_WAIT_SECONDS` non ne arrivano
  altre, poi è un solo turno. Didascalie, nomi e contenuto dei file non vanno nei log.
- **Voce**: a una nota vocale la risposta, dopo il testo, arriva anche come messaggio vocale (`sendVoice`), se
  l'impostazione `voice_replies` lo vuole; lo decide il hub.
- **Uscita**: il hub decide cosa può partire (regola di sensibilità); qui si manda l'HTML di Telegram, con "sta
  scrivendo" mentre il turno gira e i pulsanti "Mostra qui" e quelli dei task e delle approvazioni (callback, i cui dati
  li sceglie il hub) e "Apri nell'app" (link alla Web UI). Un messaggio che risponde a un altro porta il suo id al hub.
- **Il token** sta nel percorso degli URL della Bot API. Lo aggiunge solo `_BotTransport`, dopo che httpx ha costruito
  la richiesta: la richiesta che httpx scrive nei log e allega alle eccezioni non lo contiene. In più ogni messaggio di
  errore passa da `redact`, e un filtro lo toglie dai log di questo modulo e di httpx.
"""
from __future__ import annotations

import json
import logging
import re
import socket
import threading
import time
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Dict, FrozenSet, Iterator, List, Optional, Sequence, Tuple

import httpx

from app.channels import hearing, render, threads, user_chat, voice
from app.channels.base import Capabilities, Channel, InboundMessage, OutgoingMessage
from app.channels.hub import COMMANDS_HELP, GONE, ChannelHub
from app.core import image_utils, runtime_settings
from app.security.flows import Label, tag_of
from app.users import store

logger = logging.getLogger("channels.telegram")

CHANNEL_ID = "telegram"
API_BASE = "https://api.telegram.org"
MAX_MESSAGE_LENGTH = 4096  # limite di Telegram per il testo di un messaggio
MAX_MESSAGES = 5  # oltre, l'inizio della risposta e il link all'app
CALLBACK_DATA_LIMIT = 64  # byte ammessi in `callback_data`
POLL_TIMEOUT_SECONDS = 25  # attesa lunga di getUpdates
MAX_BACKOFF_SECONDS = 60
STOP_JOIN_SECONDS = 5
TYPING_DELAY_SECONDS = 0.5  # un comando risponde prima: niente "sta scrivendo" per un attimo
TYPING_INTERVAL_SECONDS = 4  # Telegram mostra l'azione per circa 5 secondi
RETRY_AFTER_LIMIT_SECONDS = 30  # un 429 con un'attesa più lunga non si ritenta
ALLOWED_UPDATES = ["message", "callback_query"]
FILE_PREFIX = "/file/"
REVEAL_PREFIX = "reveal:"
FORWARD_FIELDS = ("forward_origin", "forward_from", "forward_from_chat", "forward_sender_name", "forward_date")
STYLE_HINT = ("Rispondi in una chat di Telegram, letta spesso dal telefono: vai al punto, con paragrafi brevi; "
              "evita le tabelle larghe.")

START_TEXT = f"Ciao! Scrivimi o mandami una foto e ti risponde l'agente.\n{COMMANDS_HELP}"
START_VOICE_LINE = "Leggo anche le note vocali."
READS = "Per ora leggo solo messaggi di testo e foto."
READS_WITH_VOICE = "Per ora leggo solo messaggi di testo, foto e note vocali."
VOICE_FAILED = "Non sono riuscito a scaricare la nota vocale: riprova."
VOICE_HEARD = "🎤 {text}"
VOICE_HEARD_LIMIT = 1000  # caratteri: basta a vedere se si è capito, e sta in un messaggio
MAX_VOICE_BYTES = 20 * 1024 * 1024  # il limite di getFile per un bot
MAX_PHOTO_BYTES = 20 * 1024 * 1024  # lo stesso limite
MAX_ALBUM_PHOTOS = 10  # quante ne ammette un album di Telegram
ALBUM_WAIT_SECONDS = 1.0  # l'album è completo quando per questo tempo non arrivano altre sue foto
PHOTO_TOO_LARGE = "L'immagine è troppo grande: al massimo 20 MB."
PHOTO_FAILED = "Non sono riuscito a leggere l'immagine: riprova."
ALBUM_FAILED = "Non sono riuscito a leggere le immagini dell'album: rimandale."
ALBUM_ONE_MISSING = "Un'immagine dell'album non si è potuta leggere: continuo senza."
ALBUM_MISSING = "{count} immagini dell'album non si sono potute leggere: continuo senza."
ALBUM_OTHERS = "Dell'album leggo solo le immagini: il resto lo salto."
REVEAL_GONE = GONE
# Un messaggio rimasto in coda da Telegram mentre il backend era fermo (fino a 24 h) non avvia un turno da solo
STALE_MESSAGE_SECONDS = 600
STALE_TEXT = ("Questo messaggio è arrivato {minutes} minuti fa, mentre il servizio era fermo: non l'ho eseguito. "
              "Se serve ancora, rimandalo.")

_START = re.compile(r"^/(start|help)(?:@\w+)?(?:\s.*)?$", re.DOTALL)
_TOKEN_SHAPE = re.compile(r"\d{3,}:[A-Za-z0-9_-]{20,}")
_URL = re.compile(r"https?://[^\s'\"]+", re.IGNORECASE)
REDACTED = "<token>"


def redact(text: Any, token: str = "") -> str:
    """Il testo senza il token: quello dato e qualunque cosa abbia la forma di un token di bot (`<id>:<segreto>`)."""
    text = str(text)
    if token:
        text = text.replace(token, REDACTED)
    return _TOKEN_SHAPE.sub(REDACTED, text)


class _RedactFilter(logging.Filter):
    """Toglie il token dalle righe di log (messaggio già formattato) dei logger a cui è attaccato."""

    def __init__(self, token: str):
        super().__init__()
        self._token = token

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        clean = redact(message, self._token)
        if clean != message:
            record.msg, record.args = clean, None
        return True


_FILTERED_LOGGERS = ("channels.telegram", "httpx")


class TelegramError(Exception):
    """Una chiamata alla Bot API non riuscita. Il messaggio non contiene mai il token."""

    def __init__(self, message: str, code: Optional[int] = None, retry_after: Optional[float] = None):
        super().__init__(message)
        self.code = code
        self.retry_after = retry_after


class FileTooLarge(TelegramError):
    """Un file oltre il limite che il canale accetta."""


@dataclass
class _Album:
    """I messaggi di un album raccolti finora; `arrived` dice che ne è arrivato un altro durante l'attesa."""
    messages: List[Dict[str, Any]]
    arrived: threading.Event = field(default_factory=threading.Event)


def _image_of(message: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Il file dell'immagine del messaggio: la misura più grande di una foto, o un documento con un tipo immagine (la foto
    mandata "come file"). None se il messaggio non ne ha."""
    sizes = [s for s in message.get("photo") or [] if isinstance(s, dict)]
    if sizes:
        return max(sizes, key=lambda s: (s.get("width", 0) * s.get("height", 0), s.get("file_size", 0)))
    document = message.get("document")
    if isinstance(document, dict) and str(document.get("mime_type") or "").startswith("image/"):
        return document
    return None


def _forwarded(message: Dict[str, Any]) -> bool:
    return any(name in message for name in FORWARD_FIELDS)


def _caption(message: Dict[str, Any]) -> str:
    caption = message.get("caption")
    return caption if isinstance(caption, str) else ""


def _replied_to(message: Dict[str, Any]) -> Optional[str]:
    replied = (message.get("reply_to_message") or {}).get("message_id")
    return str(replied) if isinstance(replied, int) else None


def _age(message: Dict[str, Any]) -> float:
    sent = message.get("date")
    return time.time() - sent if isinstance(sent, (int, float)) else 0


class _BotTransport(httpx.BaseTransport):
    """Aggiunge `/bot<token>` al percorso della richiesta solo qui, all'ultimo momento.

    httpx registra (log `HTTP Request: ...`) e allega alle eccezioni la richiesta che ha costruito, senza il token;
    un errore del trasporto si rilancia con il messaggio ripulito e senza la catena dell'eccezione originale."""

    def __init__(self, token: str, inner: httpx.BaseTransport):
        self._token = token
        self._inner = inner

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        # I file si scaricano da /file/bot<token>/<percorso>, i metodi si chiamano su /bot<token>/<metodo>
        path = request.url.path
        path = f"/file/bot{self._token}{path[len(FILE_PREFIX) - 1:]}" if path.startswith(FILE_PREFIX) else f"/bot{self._token}{path}"
        outgoing = httpx.Request(
            request.method, request.url.copy_with(path=path),
            headers=request.headers, stream=request.stream, extensions=request.extensions)
        try:
            return self._inner.handle_request(outgoing)
        except httpx.RequestError as e:
            raise type(e)(redact(e, self._token), request=request) from None
        except Exception as e:
            raise httpx.TransportError(redact(f"{type(e).__name__}: {e}", self._token), request=request) from None

    def close(self) -> None:
        self._inner.close()


class _LongPoll:
    """La connessione della `getUpdates` in attesa, per interromperla allo stop: chiudere il client non sveglia un
    thread fermo in lettura, lo `shutdown` del socket sì. `trace` è quello di httpcore e prende il socket da ogni
    connessione nuova; serve un client tutto suo, così la connessione è sempre quella dell'attesa."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._socket: Optional[socket.socket] = None
        self._cut = False

    def trace(self, event: str, info: Dict[str, Any]) -> None:
        if event in ("connection.connect_tcp.complete", "connection.start_tls.complete"):
            with self._lock:
                self._socket = info["return_value"].get_extra_info("socket")
                if self._cut:
                    self._shutdown()

    def cut(self) -> None:
        with self._lock:
            self._cut = True
            self._shutdown()

    def _shutdown(self) -> None:
        if self._socket is None:
            return
        try:
            # Quello del socket semplice anche con TLS: `SSLSocket.shutdown` toglie lo stato TLS sotto chi sta leggendo
            socket.socket.shutdown(self._socket, socket.SHUT_RDWR)
        except OSError:
            pass  # già chiusa


def _bot_transport() -> httpx.BaseTransport:
    """Il trasporto verso la Bot API (i test lo sostituiscono con una Bot API finta)."""
    return httpx.HTTPTransport()


def _make_bot_client(token: str, transport: Optional[httpx.BaseTransport] = None,
                     timeout: float = 15.0) -> httpx.Client:
    return httpx.Client(base_url=API_BASE, timeout=httpx.Timeout(timeout),
                        transport=_BotTransport(token, transport or _bot_transport()))


def _api_call(client: httpx.Client, token: str, method: str, params: Dict[str, Any],
              read_timeout: Optional[float] = None, extensions: Optional[Dict[str, Any]] = None,
              files: Optional[Dict[str, Any]] = None) -> Any:
    """Una chiamata alla Bot API: il risultato, o TelegramError con il messaggio già ripulito dal token. Con `files`
    la richiesta è multipart e ogni parametro è un testo o un numero; altrimenti è JSON."""
    timeout = httpx.Timeout(15.0, read=read_timeout) if read_timeout else httpx.USE_CLIENT_DEFAULT
    body: Dict[str, Any] = {"data": params, "files": files} if files else {"json": params}
    try:
        response = client.post(f"/{method}", timeout=timeout, extensions=extensions, **body)
    except httpx.HTTPError as e:
        raise TelegramError(redact(f"{method}: {type(e).__name__}: {e}", token)) from None
    try:
        body = response.json()
    except ValueError:
        raise TelegramError(f"{method}: risposta non JSON (HTTP {response.status_code})",
                            code=response.status_code) from None
    if not isinstance(body, dict) or not body.get("ok"):
        body = body if isinstance(body, dict) else {}
        code = body.get("error_code") or response.status_code
        retry_after = (body.get("parameters") or {}).get("retry_after")
        # Telegram ripete l'indirizzo di un pulsante che non accetta: quello di un viaggio basta ad aprirlo
        description = _URL.sub("<indirizzo>", str(body.get("description") or ""))
        raise TelegramError(redact(f"{method}: {code} {description}".strip(), token),
                            code=code, retry_after=retry_after)
    return body.get("result")


def parse_allowed_users(raw: str) -> FrozenSet[int]:
    """`TELEGRAM_ALLOWED_USERS`: id numerici separati da virgola. Un valore che non è un id positivo è un errore."""
    ids = set()
    for part in (raw or "").split(","):
        part = part.strip()
        if not part:
            continue
        if not part.isdigit() or int(part) <= 0:
            raise ValueError(f"TELEGRAM_ALLOWED_USERS contiene {part!r}: servono id numerici, separati da virgola")
        ids.add(int(part))
    return frozenset(ids)


class TelegramChannel(Channel):
    def __init__(self, token: str, allowed_users: FrozenSet[int], hub: ChannelHub, clearance: Label = Label.INTERNAL,
                 transport: Optional[httpx.BaseTransport] = None, poll_timeout: int = POLL_TIMEOUT_SECONDS):
        if not token:
            raise ValueError("Serve il token del bot")
        if not allowed_users:
            raise ValueError("Serve almeno un utente ammesso")
        self._token = token
        self._allowed = frozenset(allowed_users)
        self._hub = hub
        self._transport = transport
        self._poll_timeout = poll_timeout
        self._caps = Capabilities(
            max_message_length=MAX_MESSAGE_LENGTH, text_format="html", buttons=True,
            accepted_inputs=("text", "photo", "voice"),  # la voce solo con un modello che ascolta
            voice=True,
            style_hint=STYLE_HINT, clearance=clearance, confirm_up_to=Label.PRIVATE, max_messages=MAX_MESSAGES)
        self._client: Optional[httpx.Client] = None
        self._thread: Optional[threading.Thread] = None
        self._stopping = threading.Event()
        self._long_poll = _LongPoll()
        self._lock = threading.Lock()  # offset e gestione di un lotto di update
        self._offset: Optional[int] = None  # il prossimo update da chiedere
        self._acked: Optional[int] = None  # l'offset che Telegram ha già ricevuto (update precedenti confermati)
        self._filter = _RedactFilter(token)
        self.ignored: Counter = Counter()  # messaggi e pulsanti scartati, per tipo
        self.last_error: Optional[str] = None  # l'ultimo errore della Bot API (già ripulito); None dopo una lettura riuscita
        self._ignored_users: set = set()
        self._username: Optional[str] = None
        self._sleep: Callable[[float], None] = time.sleep
        self.album_wait = ALBUM_WAIT_SECONDS
        self._albums: Dict[Tuple[str, str], _Album] = {}  # (chat, media_group_id): gli album ancora in arrivo
        self._albums_lock = threading.Lock()  # non `_lock`: chi aspetta un album non ferma il polling

    # --- Channel -------------------------------------------------------------------------------

    @property
    def id(self) -> str:
        return CHANNEL_ID

    @property
    def capabilities(self) -> Capabilities:
        return self._caps

    @property
    def running(self) -> bool:
        """Il ciclo di polling è attivo."""
        thread = self._thread
        return thread is not None and thread.is_alive() and not self._stopping.is_set()

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        for name in _FILTERED_LOGGERS:
            logging.getLogger(name).addFilter(self._filter)
        self._stopping = threading.Event()
        self._long_poll = _LongPoll()
        self._client = self._make_client()
        self._thread = threading.Thread(target=self._poll_loop, name="telegram-poll", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        thread = self._thread
        if thread is None:
            return
        self._stopping.set()
        # Gli update di una risposta interrotta non sono confermati: Telegram li ridà al prossimo avvio
        self._long_poll.cut()
        thread.join(STOP_JOIN_SECONDS)
        if thread.is_alive():
            logger.warning("Il ciclo di Telegram non si è fermato in tempo: si chiude il client")
        self._acknowledge()  # a ciclo fermo l'offset è quello definitivo
        client, self._client, self._thread = self._client, None, None
        if client is not None:
            client.close()
        for name in _FILTERED_LOGGERS:
            logging.getLogger(name).removeFilter(self._filter)

    def _make_client(self) -> httpx.Client:
        return _make_bot_client(self._token, self._transport)

    def owner_chat(self) -> Optional[str]:
        """L'utente ammesso a cui l'agente scrive per primo: il primo dell'elenco (che le impostazioni tengono in ordine)."""
        return str(min(self._allowed))

    def deliver(self, chat_id: str, message: OutgoingMessage) -> List[str]:
        chunks = [c for c in message.chunks if render.html_to_text(c).strip()] or [render.literal("(vuoto)", self._caps)]
        markup = self._keyboard(message)
        ids = []
        for i, chunk in enumerate(chunks):
            last = i == len(chunks) - 1
            sent = self._send_message(chat_id, chunk, markup if last else None, message.link if last else None)
            if sent is not None:
                ids.append(sent)
        return ids

    def voice_replies(self) -> bool:
        return runtime_settings.get("telegram", "voice_replies")

    def deliver_voice(self, chat_id: str, audio: bytes, seconds: int, reply_to: Optional[str] = None) -> Optional[str]:
        params: Dict[str, Any] = {"chat_id": _chat(chat_id), "duration": seconds}
        if reply_to:
            # In una richiesta multipart gli oggetti vanno scritti in JSON
            params["reply_parameters"] = json.dumps({"message_id": int(reply_to), "allow_sending_without_reply": True})
        try:
            return _message_id(self._call_sending("sendVoice", params, files={"voice": ("risposta.ogg", audio, "audio/ogg")}))
        except TelegramError as e:
            logger.warning(f"sendVoice non riuscita: {e}")
            raise

    # --- chiamate alla Bot API -------------------------------------------------------------------

    def _call(self, method: str, params: Dict[str, Any], read_timeout: Optional[float] = None,
              client: Optional[httpx.Client] = None, extensions: Optional[Dict[str, Any]] = None,
              files: Optional[Dict[str, Any]] = None) -> Any:
        client = client or self._client
        if client is None:
            raise TelegramError(f"{method}: canale fermo")
        try:
            return _api_call(client, self._token, method, params, read_timeout, extensions, files)
        except TelegramError as e:
            self.last_error = str(e)
            raise

    def _call_sending(self, method: str, params: Dict[str, Any], files: Optional[Dict[str, Any]] = None) -> Any:
        """Un invio: con un 429 si aspetta quanto chiede Telegram (se è poco) e si ritenta una volta."""
        try:
            return self._call(method, params, files=files)
        except TelegramError as e:
            if e.code != 429 or e.retry_after is None or e.retry_after > RETRY_AFTER_LIMIT_SECONDS:
                raise
            self._sleep(float(e.retry_after))
            return self._call(method, params, files=files)

    def _send_message(self, chat_id: str, text: str, markup: Optional[Dict[str, Any]], link: Optional[str]) -> Optional[str]:
        """Manda un messaggio; restituisce il suo id (None se Telegram non lo dice)."""
        params: Dict[str, Any] = {"chat_id": _chat(chat_id), "text": text, "parse_mode": "HTML",
                                  "link_preview_options": {"is_disabled": True}}
        if markup:
            params["reply_markup"] = markup
        try:
            return _message_id(self._call_sending("sendMessage", params))
        except TelegramError as e:
            if e.code != 400:
                raise
            # HTML rifiutato o pulsante con un URL che Telegram non accetta: si manda testo semplice, il link in chiaro
            logger.warning(f"sendMessage rifiutato ({e}): lo mando come testo semplice")
        callbacks = [[b for b in row if "url" not in b] for row in (markup or {}).get("inline_keyboard", [])]
        callbacks = [row for row in callbacks if row]
        urls = [b for row in (markup or {}).get("inline_keyboard", []) for b in row if "url" in b]
        links = "".join(f"\n{link}" if b["url"] == link else f"\n{b['text']}: {b['url']}" for b in urls)
        plain = render.html_to_text(text)[:MAX_MESSAGE_LENGTH - len(links)] + links
        fallback: Dict[str, Any] = {"chat_id": _chat(chat_id), "text": plain,
                                    "link_preview_options": {"is_disabled": True}}
        if callbacks:
            fallback["reply_markup"] = {"inline_keyboard": callbacks}
        return _message_id(self._call_sending("sendMessage", fallback))

    def _keyboard(self, message: OutgoingMessage) -> Optional[Dict[str, Any]]:
        row = []
        for action in message.actions:
            if action.kind in ("reveal", "callback") and action.token:
                data = REVEAL_PREFIX + action.token if action.kind == "reveal" else action.token
                if len(data.encode()) <= CALLBACK_DATA_LIMIT:
                    row.append({"text": action.label, "callback_data": data})
                else:
                    logger.warning("Pulsante tolto: i suoi dati superano i 64 byte di Telegram")
            elif action.kind == "open" and message.link:
                row.append({"text": action.label, "url": message.link})
            elif action.kind == "link" and action.url:
                row.append({"text": action.label, "url": action.url})
        if not row:
            return None
        return {"inline_keyboard": [[button] for button in row] if message.stacked else [row]}

    # --- ricezione -------------------------------------------------------------------------------

    def _poll_loop(self) -> None:
        with self._make_client() as client:
            self._poll(client)

    def _poll(self, client: httpx.Client) -> None:
        stopping, long_poll = self._stopping, self._long_poll
        failures = 0
        while not stopping.is_set():
            with self._lock:
                offset = self._offset
            params: Dict[str, Any] = {"timeout": self._poll_timeout, "allowed_updates": ALLOWED_UPDATES}
            if offset is not None:
                params["offset"] = offset
            try:
                updates = self._call("getUpdates", params, read_timeout=self._poll_timeout + 15, client=client,
                                     extensions={"trace": long_poll.trace})
            except TelegramError as e:
                if stopping.is_set():
                    break
                failures += 1
                delay = _backoff(failures, e.retry_after)
                logger.warning(f"getUpdates non riuscita ({e}){_hint(e)}; nuovo tentativo tra {delay:.0f} s")
                stopping.wait(delay)
                continue
            failures = 0
            self.last_error = None
            with self._lock:
                if offset is not None:
                    self._acked = offset
                if stopping.is_set():
                    break  # il lotto non è confermato: Telegram lo ridà al prossimo avvio
                for update in updates or []:
                    self._take(update)

    def _take(self, update: Any) -> Optional[threading.Thread]:
        """Un update: l'offset avanza comunque (un update che fallisce non torna all'infinito)."""
        if not isinstance(update, dict) or not isinstance(update.get("update_id"), int):
            return None
        self._offset = max(self._offset or 0, update["update_id"] + 1)
        try:
            return self._handle_update(update)
        except Exception as e:
            logger.error(f"Update {update['update_id']} non gestito: {redact(e, self._token)}")
            return None

    def _acknowledge(self) -> None:
        with self._lock:
            offset = self._offset
        params: Dict[str, Any] = {"timeout": 0, "limit": 1}
        if offset is not None:
            params["offset"] = offset
        try:
            self._call("getUpdates", params)
            with self._lock:
                self._acked = offset
        except TelegramError as e:
            logger.warning(f"Conferma degli update alla chiusura non riuscita: {e}")

    def _handle_update(self, update: Dict[str, Any]) -> Optional[threading.Thread]:
        if "message" in update:
            return self._on_message(update["message"])
        if "callback_query" in update:
            return self._on_callback(update["callback_query"])
        return None

    def _allowed_private(self, user_id: Any, chat: Dict[str, Any]) -> bool:
        """Un utente ammesso, nella sua chat privata con il bot (in una chat privata l'id della chat è quello dell'utente)."""
        return (isinstance(user_id, int) and user_id in self._allowed
                and chat.get("type") == "private" and chat.get("id") == user_id)

    def _ignore(self, kind: str, user_id: Any) -> None:
        self.ignored[kind] += 1
        if user_id not in self._ignored_users and len(self._ignored_users) < 1000:
            self._ignored_users.add(user_id)
            logger.info(f"Telegram: {kind} da un utente non ammesso o fuori da una chat privata (id {user_id}): "
                        f"ignorato. Per ammetterlo, aggiungi l'id a TELEGRAM_ALLOWED_USERS")

    def _on_message(self, message: Dict[str, Any]) -> Optional[threading.Thread]:
        user_id = (message.get("from") or {}).get("id")
        chat = message.get("chat") or {}
        if not self._allowed_private(user_id, chat):
            return self._from_user(message, user_id, chat)
        chat_id = str(chat["id"])
        if message.get("media_group_id"):
            return self._collect((chat_id, str(message["media_group_id"])), message)
        age = _age(message)
        if age > STALE_MESSAGE_SECONDS:
            self.ignored["stale"] += 1
            return self._spawn(self._reply, chat_id, STALE_TEXT.format(minutes=int(age // 60)))
        text = message.get("text")
        note = message.get("voice") if voice.can_listen() else None
        image = _image_of(message)
        if not isinstance(text, str) and not isinstance(note, dict) and image is None:
            return self._spawn(self._reply, chat_id, _reads())
        forwarded = _forwarded(message)
        if isinstance(text, str) and not forwarded and _START.match(text.strip()):
            return self._spawn(self._reply, chat_id, _start_text())
        if isinstance(text, str):
            note = image = None  # un messaggio di testo non porta altro
        elif image is not None:
            text, note = _caption(message), None
        else:
            text = ""
        inbound = InboundMessage(CHANNEL_ID, chat_id, str(user_id), text, forwarded=forwarded, reply_to=_replied_to(message))
        return self._spawn(self._run_inbound, inbound, note, [image] if image is not None else [])

    def _from_user(self, message: Dict[str, Any], user_id: Any, chat: Dict[str, Any]) -> Optional[threading.Thread]:
        """Chi non è ammesso: un utente collegato parla con il suo ruolo (app.channels.user_chat), uno sconosciuto può solo
        collegarsi con un codice valido. Tutti gli altri non ricevono niente, nemmeno un rifiuto."""
        if not isinstance(user_id, int) or chat.get("type") != "private" or chat.get("id") != user_id:
            self._ignore("message", user_id)
            return None
        chat_id = str(user_id)
        text = message.get("text") if isinstance(message.get("text"), str) else None
        forwarded = _forwarded(message)
        welcome = None if forwarded else user_chat.accept(chat_id, text)
        if welcome is not None:
            return self._spawn(self._reply, chat_id, welcome)
        if store.telegram_user(chat_id) is None:
            self._ignore("message", user_id)
            return None
        age = _age(message)
        if age > STALE_MESSAGE_SECONDS:
            self.ignored["stale"] += 1
            return self._spawn(self._reply, chat_id, STALE_TEXT.format(minutes=int(age // 60)))
        return self._spawn(self._answer_user, chat_id, text, forwarded)

    def _answer_user(self, chat_id: str, text: Optional[str], forwarded: bool) -> None:
        try:
            with self._shows_typing(chat_id):
                user_chat.handle(self, chat_id, chat_id, text, forwarded)
        except Exception as e:
            logger.error(f"Messaggio di un utente non gestito: {type(e).__name__}")
            self._reply(chat_id, user_chat.FAILED)

    def username(self) -> Optional[str]:
        """Il nome del bot, letto una volta."""
        if self._username is None:
            try:
                me = self._call("getMe", {})
            except TelegramError as e:
                logger.warning(f"getMe non riuscita: {e}")
                return None
            name = me.get("username") if isinstance(me, dict) else None
            self._username = name if isinstance(name, str) and name else None
        return self._username

    def _collect(self, key: Tuple[str, str], message: Dict[str, Any]) -> Optional[threading.Thread]:
        """Un messaggio di un album: il primo avvia il thread che aspetta gli altri, gli altri si aggiungono."""
        with self._albums_lock:
            album = self._albums.get(key)
            if album is not None:
                album.messages.append(message)
                album.arrived.set()
                return None
            album = self._albums[key] = _Album([message])
        return self._spawn(self._run_album, key, album)

    def _run_album(self, key: Tuple[str, str], album: _Album) -> None:
        """Aspetta che l'album sia completo, poi ne fa un turno solo; ciò che non va si dice una volta per tutto l'album."""
        while True:
            arrived = album.arrived.wait(self.album_wait)
            with self._albums_lock:
                if not arrived and not album.arrived.is_set():
                    del self._albums[key]
                    break
                album.arrived.clear()
        chat_id = key[0]
        items = sorted(album.messages, key=lambda m: m.get("message_id", 0))
        age = max(_age(m) for m in items)
        if age > STALE_MESSAGE_SECONDS:
            self.ignored["stale"] += len(items)
            self._reply(chat_id, STALE_TEXT.format(minutes=int(age // 60)))
            return
        images = [image for image in map(_image_of, items) if image is not None]
        if not images:
            self._reply(chat_id, _reads())
            return
        if len(images) < len(items):
            self._reply(chat_id, ALBUM_OTHERS)
        inbound = InboundMessage(
            CHANNEL_ID, chat_id, str((items[0].get("from") or {}).get("id")), "\n".join(filter(None, map(_caption, items))),
            forwarded=any(map(_forwarded, items)), reply_to=next(filter(None, map(_replied_to, items)), None))
        self._run_inbound(inbound, files=images, album=True)

    def _on_callback(self, query: Dict[str, Any]) -> Optional[threading.Thread]:
        """Un pulsante premuto: vale solo dall'utente ammesso e nella chat del messaggio che lo porta (il hub controlla
        anche che il token sia di quella chat)."""
        user_id = (query.get("from") or {}).get("id")
        chat = (query.get("message") or {}).get("chat") or {}
        if not self._allowed_private(user_id, chat) or not query.get("id"):
            self._ignore("callback", user_id)
            return None
        return self._spawn(self._resolve_callback, str(query["id"]), str(chat["id"]), str(user_id),
                           str(query.get("data") or ""))

    def _resolve_callback(self, query_id: str, chat_id: str, user_id: str, data: str) -> None:
        if data.startswith(REVEAL_PREFIX):
            answer = None if self._hub.reveal(data[len(REVEAL_PREFIX):], chat_id) else REVEAL_GONE
        else:
            answer = self._hub.callback(CHANNEL_ID, chat_id, user_id, data)
        params: Dict[str, Any] = {"callback_query_id": query_id}
        if answer:
            params["text"] = answer
        try:
            self._call("answerCallbackQuery", params)
        except TelegramError as e:
            logger.warning(f"answerCallbackQuery non riuscita: {e}")

    def _download(self, file_id: Any, limit: int) -> bytes:
        """Un file mandato al bot: `getFile` dà il percorso, poi si scarica fermandosi oltre `limit` byte."""
        info = self._call("getFile", {"file_id": file_id})
        path = info.get("file_path") if isinstance(info, dict) else None
        client = self._client
        if not isinstance(path, str) or not path or client is None:
            raise TelegramError("getFile: nessun percorso")
        data = bytearray()
        try:
            with client.stream("GET", f"{FILE_PREFIX}{path}") as response:
                if response.status_code != 200:
                    raise TelegramError(f"file: HTTP {response.status_code}", code=response.status_code)
                for block in response.iter_bytes():
                    data += block
                    if len(data) > limit:
                        raise FileTooLarge("file troppo grande")
        except httpx.HTTPError as e:
            raise TelegramError(redact(f"file: {type(e).__name__}: {e}", self._token)) from None
        return bytes(data)

    def _hear(self, message: InboundMessage, note: Dict[str, Any]) -> Optional[InboundMessage]:
        """La nota vocale come messaggio di testo, dopo aver mostrato all'utente cosa si è capito; None se non si può
        (l'utente riceve il motivo). Il testo trascritto non va nei log."""
        try:
            seconds = note.get("duration")
            if isinstance(seconds, (int, float)) and seconds > voice.MAX_SECONDS:
                raise voice.VoiceError(f"L'audio è troppo lungo: al massimo {voice.MAX_SECONDS // 60} minuti.")
            text = voice.transcribe(self._download(note.get("file_id"), MAX_VOICE_BYTES),
                                    tag_of(Label.PRIVATE, "nota vocale", untrusted=message.forwarded))
            text = hearing.corrected(text, thread_id=threads.current_thread(self.id, message.chat_id))
        except voice.VoiceError as e:
            self._reply(message.chat_id, str(e))
            return None
        except TelegramError as e:
            logger.warning(f"Nota vocale non scaricata: {e}")
            self._reply(message.chat_id, VOICE_FAILED)
            return None
        shown = text if len(text) <= VOICE_HEARD_LIMIT else text[:VOICE_HEARD_LIMIT].rstrip() + "…"
        self._reply(message.chat_id, VOICE_HEARD.format(text=shown))
        return replace(message, text=text, spoken=True)

    def _fetch_image(self, image: Dict[str, Any]) -> str:
        """L'immagine scaricata e convertita come un caricamento dalla Web UI, come data URL."""
        size = image.get("file_size")
        if isinstance(size, int) and size > MAX_PHOTO_BYTES:  # getFile rifiuterebbe: si dice subito perché
            raise FileTooLarge("file troppo grande")
        data = self._download(image.get("file_id"), MAX_PHOTO_BYTES)
        optimized, mime, _, _ = image_utils.optimize_upload(data, content_type=str(image.get("mime_type") or ""))
        return image_utils.to_data_url(optimized, mime)

    def _see(self, message: InboundMessage, files: Sequence[Dict[str, Any]], album: bool) -> Optional[InboundMessage]:
        """Il messaggio con le sue immagini. Quelle che non si leggono si dicono all'utente; None se non ne resta nessuna."""
        images: List[str] = []
        failure = PHOTO_FAILED
        for image in files[:MAX_ALBUM_PHOTOS]:
            try:
                images.append(self._fetch_image(image))
            except FileTooLarge:
                failure = PHOTO_TOO_LARGE
            except TelegramError as e:
                logger.warning(f"Immagine non scaricata: {e}")
            except Exception as e:
                logger.warning(f"Immagine non letta: {type(e).__name__}")  # solo il tipo: l'errore può citare il file
        missing = len(files) - len(images)
        if not images:
            self._reply(message.chat_id, ALBUM_FAILED if album else failure)
            return None
        if missing:
            self._reply(message.chat_id, ALBUM_ONE_MISSING if missing == 1 else ALBUM_MISSING.format(count=missing))
        return replace(message, images=tuple(images))

    def _run_inbound(self, message: InboundMessage, note: Optional[Dict[str, Any]] = None,
                     files: Sequence[Dict[str, Any]] = (), album: bool = False) -> None:
        with self._shows_typing(message.chat_id):
            if note is not None:
                ready = self._hear(message, note)
            else:
                ready = self._see(message, files, album) if files else message
            if ready is not None:
                self._hub.handle_inbound(ready)

    @contextmanager
    def _shows_typing(self, chat_id: str) -> Iterator[None]:
        done = threading.Event()
        threading.Thread(target=self._typing, args=(chat_id, done), name="telegram-typing", daemon=True).start()
        try:
            yield
        finally:
            done.set()

    def _typing(self, chat_id: str, done: threading.Event) -> None:
        delay = TYPING_DELAY_SECONDS
        while not done.wait(delay):
            try:
                self._call("sendChatAction", {"chat_id": _chat(chat_id), "action": "typing"})
            except TelegramError as e:
                logger.debug(f"sendChatAction non riuscita: {e}")
            delay = TYPING_INTERVAL_SECONDS

    def _reply(self, chat_id: str, text: str) -> None:
        try:
            self.deliver(chat_id, OutgoingMessage([render.literal(text, self._caps)]))
        except TelegramError as e:
            logger.warning(f"Risposta a {chat_id} non consegnata: {e}")

    def _spawn(self, target: Callable[..., None], *args: Any) -> threading.Thread:
        worker = threading.Thread(target=target, args=args, name="telegram-update", daemon=True)
        worker.start()
        return worker


def _reads() -> str:
    """Cosa il bot legge, per chi gli manda altro."""
    return READS_WITH_VOICE if voice.can_listen() else READS


def _start_text() -> str:
    return f"{START_TEXT}\n{START_VOICE_LINE}" if voice.can_listen() else START_TEXT


def _message_id(result: Any) -> Optional[str]:
    message_id = result.get("message_id") if isinstance(result, dict) else None
    return str(message_id) if isinstance(message_id, int) else None


def _chat(chat_id: str) -> Any:
    return int(chat_id) if str(chat_id).lstrip("-").isdigit() else chat_id


def _backoff(failures: int, retry_after: Optional[float]) -> float:
    delay = min(MAX_BACKOFF_SECONDS, 2 ** (failures - 1))
    return float(max(delay, min(retry_after or 0, MAX_BACKOFF_SECONDS * 5)))


def _hint(error: TelegramError) -> str:
    if error.code == 401:
        return ": il token è stato rifiutato, controlla il token del bot (Impostazioni > Canali o TELEGRAM_BOT_TOKEN)"
    if error.code == 409:
        return ": un'altra istanza legge lo stesso bot, oppure il bot ha un webhook (questo canale usa il long polling)"
    return ""


# --- configurazione ---------------------------------------------------------------------------------

def config_problem(r: runtime_settings.Resolved) -> Optional[str]:
    """Perché il canale non si costruisce, quando la UI non lo vede dai campi (token illeggibile, utenti del `.env` non
    validi); None se manca solo il token, è spento o non ha utenti: quello si legge dai campi."""
    if r.secrets_unreadable:
        return "Il token salvato non si legge (API_SECRET_KEY è cambiata?): inseriscilo di nuovo."
    if not r.secret("bot_token").strip():
        return None
    if "allowed_users" in r.env_errors and r.values["allowed_users"][1] != "ui":
        return r.env_errors["allowed_users"]
    return None


def from_settings(hub: ChannelHub, transport: Optional[httpx.BaseTransport] = None) -> Optional[TelegramChannel]:
    """Il canale dai valori effettivi (UI, altrimenti `.env`), o None (con il motivo nel log) se è spento o
    configurato a metà."""
    r = runtime_settings.snapshot("telegram")
    token = r.secret("bot_token").strip()
    problem = config_problem(r)
    if problem:
        logger.error(f"Canale Telegram non avviato: {problem}")
        return None
    if not token:
        logger.debug("Canale Telegram spento: nessun token del bot")
        return None
    if not r.value("enabled"):
        logger.info("Canale Telegram spento dalle impostazioni")
        return None
    allowed = frozenset(r.value("allowed_users"))
    if not allowed:
        logger.error("Canale Telegram non avviato: con il token servono gli utenti ammessi (TELEGRAM_ALLOWED_USERS, id "
                     "numerici separati da virgola, oppure Impostazioni > Canali)")
        return None
    clearance = Label.parse(r.value("clearance"), Label.PUBLIC)
    return TelegramChannel(token, allowed, hub, clearance=clearance, transport=transport)


def apply_settings(hub: Optional[ChannelHub] = None) -> Optional[TelegramChannel]:
    """Dopo un salvataggio delle impostazioni: il canale nuovo prende il posto del vecchio (che si ferma), oppure il
    vecchio si ferma e basta se ora è spento o incompleto. Nessun riavvio del backend."""
    from app.channels.hub import get_hub
    hub = hub or get_hub()
    channel = from_settings(hub)
    if channel is None:
        if hub.unregister(CHANNEL_ID) is not None:
            logger.info("Canale Telegram fermato dalle impostazioni")
        return None
    store.unlink_admins(channel._allowed)
    hub.replace(channel)
    logger.info(f"Canale Telegram riconfigurato: {len(channel._allowed)} utenti ammessi, livello "
                f"{channel.capabilities.clearance.key} senza conferma")
    return channel


def probe(token: str) -> Dict[str, Any]:
    """"Prova il bot": `getMe` con il token dato. Solo `{ok, bot_username, error}`: mai il token, nemmeno nell'errore."""
    log_filter = _RedactFilter(token)
    for name in _FILTERED_LOGGERS:
        logging.getLogger(name).addFilter(log_filter)
    try:
        with _make_bot_client(token, timeout=10.0) as client:
            me = _api_call(client, token, "getMe", {})
    except TelegramError as e:
        return {"ok": False, "bot_username": None, "error": redact(f"{e}{_hint(e)}", token)}
    finally:
        for name in _FILTERED_LOGGERS:
            logging.getLogger(name).removeFilter(log_filter)
    username = me.get("username") if isinstance(me, dict) else None
    return {"ok": True, "bot_username": username if isinstance(username, str) else None, "error": None}


def register_configured(hub: ChannelHub) -> Optional[TelegramChannel]:
    """Registra il canale nel hub se è configurato (una volta sola): parte con il hub, nel lifespan dell'applicazione."""
    existing = hub.get(CHANNEL_ID)
    if existing is not None:
        return existing  # type: ignore[return-value]
    channel = from_settings(hub)
    if channel is not None:
        store.unlink_admins(channel._allowed)
        hub.register(channel)
        logger.info(f"Canale Telegram configurato: {len(channel._allowed)} utenti ammessi, livello "
                    f"{channel.capabilities.clearance.key} senza conferma")
    return channel
