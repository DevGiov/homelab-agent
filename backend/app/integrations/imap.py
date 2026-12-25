"""La lettura di una casella IMAP, in sola lettura: `EXAMINE`, `UID SEARCH`, `UID FETCH ... BODY.PEEK[]`. Nessun comando
che scrive, e nessun messaggio si segna come letto.

Ogni operazione sul socket ha un timeout, e la connessione intera ha un tetto: un server che risponde a gocce non tiene fermo
chi legge. Gli errori escono come `MailError` con una frase fissa: il testo del server può ripetere il nome dell'utente, e
non si salva né si registra."""
import base64
import imaplib
import re
import socket
import ssl
import threading
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Iterator, List, Mapping, Optional

TIMEOUT = 15.0
# Di un messaggio si scarica al massimo tanto: il testo sta in testa, il resto sono allegati
MAX_BYTES = 256 * 1024
MAX_FOLDER = 200

INCOMPLETE = "Mancano server, utente o password: completa l'integrazione."
REFUSED = "Accesso rifiutato dal server: controlla utente e password (con Gmail serve una password per le app)."
NO_FOLDER = "La cartella non esiste o non si può leggere."
TOO_SLOW = "Il server non risponde in tempo."
UNEXPECTED = "Il server ha risposto in modo inatteso."

_INTERNALDATE = re.compile(rb'INTERNALDATE "([^"]+)"')
_FLAGS = re.compile(rb"FLAGS \(([^)]*)\)")


class MailError(Exception):
    """La casella non si riesce a leggere. Il messaggio è sempre una frase di questo codice."""


@dataclass(frozen=True)
class Account:
    """Le credenziali di una casella: `id` è quello dell'integrazione."""
    id: str
    name: str
    host: str
    port: int
    user: str = field(repr=False)
    password: str = field(repr=False)
    ssl: bool = True

    def matches(self, wanted: str) -> bool:
        """`wanted`: il nome, l'indirizzo o l'id."""
        return wanted.strip().casefold() in {self.id.casefold(), self.name.casefold(), self.user.casefold()}


def account(account_id: str, name: str, config: Mapping[str, Any], secrets: Mapping[str, Any]) -> Account:
    try:
        port = int(config.get("imap_port") or 993)
    except (TypeError, ValueError):
        port = 993
    return Account(account_id, name, str(config.get("imap_host") or ""), port, str(config.get("imap_user") or ""),
                   str(secrets.get("imap_password") or ""), bool(config.get("imap_use_ssl", True)))


def tls_context() -> ssl.SSLContext:
    """Il certificato del server si controlla: senza, la password va a chiunque risponda a quel nome."""
    return ssl.create_default_context()


def describe(error: BaseException) -> str:
    """La frase di un errore di rete o di protocollo, senza niente di ciò che ha detto il server."""
    if isinstance(error, TimeoutError):
        return TOO_SLOW
    if isinstance(error, ssl.SSLError):
        return "Connessione sicura (TLS) non riuscita: controlla porta, SSL e certificato del server."
    if isinstance(error, imaplib.IMAP4.abort):
        return "Il server ha chiuso la connessione."
    if isinstance(error, imaplib.IMAP4.error):
        return UNEXPECTED
    if isinstance(error, OSError):
        return "Server non raggiungibile: controlla indirizzo e porta."
    return UNEXPECTED


class _Capped:
    """Dopo `seconds` il socket si chiude, qualunque cosa il server stia ancora mandando."""

    def __init__(self, host: str, port: int, seconds: float, **options: Any):
        self.expired = False
        self.timer = threading.Timer(seconds, self._expire)
        self.timer.daemon = True
        self.timer.start()
        try:
            super().__init__(host, port, timeout=TIMEOUT, **options)
        except BaseException:
            self.timer.cancel()
            if self.expired:
                raise TimeoutError from None
            raise

    def open(self, *args: Any, **kwargs: Any) -> None:
        super().open(*args, **kwargs)
        if self.expired:
            raise TimeoutError

    def _expire(self) -> None:
        self.expired = True
        with suppress(OSError, AttributeError):  # AttributeError: il socket non c'è ancora
            self.sock.shutdown(socket.SHUT_RDWR)


class _Plain(_Capped, imaplib.IMAP4):
    pass


class _Tls(_Capped, imaplib.IMAP4_SSL):
    pass


def _utf7(name: str) -> str:
    """Il nome di una cartella nella codifica di IMAP (UTF-7 modificato, RFC 3501)."""
    out: List[str] = []
    other: List[str] = []

    def flush() -> None:
        if other:
            code = base64.b64encode("".join(other).encode("utf-16-be")).decode().rstrip("=").replace("/", ",")
            out.append(f"&{code}-")
            other.clear()

    for ch in name:
        if " " <= ch <= "~":
            flush()
            out.append("&-" if ch == "&" else ch)
        else:
            other.append(ch)
    flush()
    return "".join(out)


def valid_folder(name: str) -> bool:
    """Senza a capo né altri caratteri di controllo: il nome finisce in un comando."""
    return 0 < len(name) <= MAX_FOLDER and name.isprintable()


def _quoted(folder: str) -> str:
    escaped = _utf7(folder).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


@dataclass(frozen=True)
class Fetched:
    raw: bytes
    received: Optional[datetime]  # la data di arrivo nella casella
    seen: bool


class Folder:
    """Una cartella aperta con `EXAMINE`."""

    def __init__(self, client: imaplib.IMAP4, uidvalidity: int, exists: int):
        self._client, self.uidvalidity, self.exists = client, uidvalidity, exists

    def search(self, *criteria: str) -> List[int]:
        """Gli UID che rispondono ai criteri, in ordine."""
        status, data = self._client.uid("SEARCH", *criteria)
        if status != "OK":
            raise MailError(UNEXPECTED)
        return sorted(int(uid) for uid in b" ".join(d for d in data if d).split() if uid.isdigit())

    def last_uid(self) -> int:
        """L'UID del messaggio più nuovo, 0 se la cartella è vuota."""
        return max(self.search("UID", "*"), default=0) if self.exists else 0

    def fetch(self, uid: int) -> Optional[Fetched]:
        """Il messaggio (i primi `MAX_BYTES`), o None se il server non lo dà."""
        status, data = self._client.uid("FETCH", str(int(uid)), f"(FLAGS INTERNALDATE BODY.PEEK[]<0.{MAX_BYTES}>)")
        if status != "OK":
            return None
        for index, part in enumerate(data):
            if isinstance(part, tuple) and b"BODY[" in part[0]:
                after = data[index + 1] if index + 1 < len(data) and isinstance(data[index + 1], bytes) else b""
                head = part[0] + b" " + after  # il server può mettere i campi prima o dopo il testo
                flags = _FLAGS.search(head)
                return Fetched(part[1], _internaldate(head), bool(flags and b"\\seen" in flags.group(1).lower()))
        return None


def _internaldate(head: bytes) -> Optional[datetime]:
    found = _INTERNALDATE.search(head)
    if not found:
        return None
    try:
        return datetime.strptime(found.group(1).decode("ascii").strip(), "%d-%b-%Y %H:%M:%S %z")
    except ValueError:
        return None


@contextmanager
def examine(box: Account, folder: str = "INBOX", seconds: float = 60.0) -> Iterator[Folder]:
    """Apre `folder` in sola lettura; `seconds` è il tetto della connessione intera. Solleva `MailError`."""
    if not (box.host and box.user and box.password):
        raise MailError(INCOMPLETE)
    if not valid_folder(folder):
        raise MailError(NO_FOLDER)
    client = None
    try:
        client = (_Tls(box.host, box.port, seconds, ssl_context=tls_context()) if box.ssl
                  else _Plain(box.host, box.port, seconds))
        try:
            client.login(box.user, box.password)
        except imaplib.IMAP4.abort:
            raise
        except (imaplib.IMAP4.error, ValueError):  # ValueError: una password che non si può scrivere in ASCII
            raise MailError(REFUSED) from None
        status, data = client.select(_quoted(folder), readonly=True)
        if status != "OK":
            raise MailError(NO_FOLDER)
        validity = client.response("UIDVALIDITY")[1][0]
        if validity is None:
            raise MailError(UNEXPECTED)
        yield Folder(client, int(validity), int(data[0] or 0))
    except (imaplib.IMAP4.error, OSError, EOFError, ValueError) as e:
        expired = client is not None and client.expired
        raise MailError(TOO_SLOW if expired else describe(e)) from None
    finally:
        if client is not None:
            client.timer.cancel()
            try:
                client.logout()
            except Exception:
                with suppress(OSError):
                    client.shutdown()
