"""Un messaggio di posta ridotto a testo: mittente, oggetto, data, il testo semplice (dall'HTML se manca) senza le citazioni
dei messaggi precedenti, i nomi degli allegati, e se è posta di massa.

Il messaggio lo scrive chiunque: niente si scarica e niente si esegue, gli allegati non si aprono, e nessun MIME o charset
sbagliato fa uscire un'eccezione."""
import email
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from email.message import EmailMessage
from email.policy import default as default_policy
from html.parser import HTMLParser
from typing import Iterator, List, Optional, Tuple

MAX_SENDER, MAX_SUBJECT, MAX_NAME, MAX_ATTACHMENTS = 200, 200, 100, 10
MAX_DEPTH = 10  # parti una dentro l'altra
BULK_PRECEDENCE = ("bulk", "list", "junk")

_FORWARD = re.compile(r"^\s*(fwd?|i|inoltr\w*)\s*:", re.IGNORECASE)
# L'inizio del messaggio a cui si risponde, nei programmi di posta più comuni
_REPLY = re.compile(
    r"^[ \t]*(?:-{3,}[ \t]*(?:Original Message|Messaggio originale)[ \t]*-{3,}"
    r"|(?:Il|On|In data)\b(?=[^\n]*\d)[^\n]{0,200}?(?:\n[^\n]{0,100}?)?(?:ha scritto|wrote)[ \t]*:[ \t]*$"
    r"|(?:From|Da)[ \t]*:[^\n]*\n(?:[^\n]*\n){0,2}?[ \t]*(?:Sent|Inviato)[ \t]*:)",
    re.MULTILINE | re.IGNORECASE)


@dataclass(frozen=True)
class Message:
    sender: str
    subject: str
    date: Optional[datetime]
    date_text: str
    text: str
    attachments: Tuple[str, ...]
    bulk: bool


def _clean(value: str) -> str:
    """Testo che si può salvare: i byte non ASCII di un'intestazione tornano caratteri, i caratteri di controllo spazi."""
    try:
        value = value.encode("utf-8", "surrogateescape").decode("utf-8", "replace")
    except UnicodeEncodeError:
        value = value.encode("utf-8", "replace").decode("utf-8")
    return "".join(ch if ch.isprintable() or ch == "\n" else " " for ch in value)


def _header(message: EmailMessage, name: str, limit: int) -> str:
    try:
        value = str(message.get(name, ""))
    except Exception:  # un'intestazione che il parser non digerisce: com'è scritta
        value = next((str(v) for k, v in message.raw_items() if k.lower() == name.lower()), "")
    return " ".join(_clean(value).split())[:limit]


def _date(message: EmailMessage) -> Optional[datetime]:
    try:
        value = message["Date"].datetime
    except Exception:
        return None
    return value.replace(tzinfo=timezone.utc) if value is not None and value.tzinfo is None else value


def _parts(part: EmailMessage, depth: int = 0) -> Iterator[Tuple[EmailMessage, bool]]:
    """(parte, se è un allegato). Un allegato non si apre, nemmeno un messaggio dentro il messaggio."""
    if part.get_content_disposition() == "attachment" or part.get_content_maintype() == "message":
        yield part, True
    elif part.is_multipart():
        if depth < MAX_DEPTH:
            for child in part.get_payload():
                yield from _parts(child, depth + 1)
    else:
        yield part, bool(part.get_filename())


def _decoded(part: EmailMessage) -> str:
    payload = part.get_payload(decode=True) or b""
    try:
        charset = part.get_content_charset() or "utf-8"
        return payload.decode("utf-8" if charset in ("us-ascii", "ascii") else charset, "replace")
    except Exception:  # un charset che non esiste o che non è un charset
        return payload.decode("utf-8", "replace")


class _HtmlText(HTMLParser):
    """Solo il testo: script e stili si saltano, le immagini e i collegamenti non si seguono."""

    SKIP = ("script", "style", "title", "template", "svg")
    BLOCK = ("p", "br", "div", "li", "tr", "table", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "hr")

    def __init__(self, skip_quotes: bool):
        super().__init__(convert_charrefs=True)
        self.skip_quotes = skip_quotes
        self.out: List[str] = []
        self._skipped: Optional[str] = None  # l'elemento che si sta saltando
        self._depth = 0

    def handle_starttag(self, tag, attrs):
        if self._skipped:
            self._depth += tag == self._skipped
            return
        quoted = self.skip_quotes and (tag == "blockquote" or "gmail_quote" in (dict(attrs).get("class") or ""))
        if tag in self.SKIP or quoted:
            self._skipped, self._depth = tag, 1
        elif tag in self.BLOCK:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if self._skipped:
            self._depth -= tag == self._skipped
            if not self._depth:
                self._skipped = None
        elif tag in self.BLOCK:
            self.out.append("\n")

    def handle_data(self, data):
        if not self._skipped:
            self.out.append(data)


def _html_text(html: str, skip_quotes: bool) -> str:
    parser = _HtmlText(skip_quotes)
    parser.feed(html)
    parser.close()
    return "".join(parser.out)


def _tidy(text: str) -> str:
    lines = (" ".join(line.split()) for line in _clean(text.replace("\r\n", "\n")).split("\n"))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _without_quotes(text: str) -> str:
    reply = _REPLY.search(text)
    if reply:
        text = text[:reply.start()]
    return "\n".join(line for line in text.split("\n") if not line.startswith(">")).strip()


def _body(parts: List[EmailMessage], forwarded: bool) -> str:
    """Il testo semplice, o quello dell'HTML. Di un messaggio inoltrato il contenuto citato è il messaggio: resta."""
    for subtype in ("plain", "html"):
        for part in parts:
            if part.get_content_type() != f"text/{subtype}":
                continue
            content = _decoded(part)
            if subtype == "html":
                stripped = _html_text(content, skip_quotes=not forwarded)
                content = stripped if stripped.strip() else _html_text(content, skip_quotes=False)
            text = _tidy(content)
            if not forwarded:
                text = _without_quotes(text) or text  # solo citazione: meglio quella che niente
            if text:
                return text
    return ""


def read(raw: bytes, limit: int) -> Optional[Message]:
    """Il messaggio, con al massimo `limit` caratteri di testo; None se non si riesce a leggere."""
    try:
        message = email.message_from_bytes(raw, policy=default_policy)
        if not message.keys():
            return None
        subject = _header(message, "Subject", MAX_SUBJECT)
        body, attachments = [], []
        for part, attached in _parts(message):
            if not attached:
                body.append(part)
                continue
            name = " ".join(_clean(part.get_filename() or "").split())[:MAX_NAME]
            if name:
                attachments.append(name)
        present = {name.lower() for name in message.keys()}
        bulk = (bool(present & {"list-unsubscribe", "list-id"})
                or _header(message, "Precedence", 20).lower() in BULK_PRECEDENCE
                or _header(message, "Auto-Submitted", 100).split(";")[0].strip().lower() not in ("", "no"))
        return Message(_header(message, "From", MAX_SENDER), subject, _date(message), _header(message, "Date", 80),
                       _body(body, bool(_FORWARD.match(subject)))[:limit], tuple(attachments[:MAX_ATTACHMENTS]), bulk)
    except Exception:  # anche RecursionError: il messaggio si conta e si salta
        return None
