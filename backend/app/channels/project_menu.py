"""I progetti da un canale (docs/tasks/T7_1_CONTRACT.md, 3.6): `/projects` li elenca, un pulsante apre lo stato e da lì
"Continua con <agente>" avvia il lavoro, come il pulsante della Web UI e senza altre conferme. Chi preme è l'utente ammesso
nella sua chat (lo controlla il canale): lanciare un agente è un suo atto, non del modello.

Ciò che esce (titoli, stato della scheda) passa dal livello del canale come il resto; i rifiuti si dicono con il motivo e
il collegamento alla Web UI. I dati di un pulsante (progetto e agente) restano in memoria sotto un token corto, perché
Telegram ne ammette 64 byte.
"""
import logging
import secrets
import threading
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from app.channels import messages, render
from app.channels.base import Action, Channel, OutgoingMessage
from app.core import runtime_settings
from app.executors import clis
from app.executors.config import ready
from app.executors.service import ExecutorError
from app.projects import card as cards
from app.projects import names, service, store
from app.security import detectors, flows

logger = logging.getLogger("channels")

SHOW_PREFIX, GO_PREFIX = "project:", "projgo:"
# Un pulsante vale un giorno; di più vecchi e oltre il tetto non se ne tengono
TTL_SECONDS = 24 * 3600
MAX_BUTTONS = 200
MAX_PROJECTS = 8
LABEL_MAX = 40
# Di `Stato` e `Prossimi passi` arrivano le prime righe
PREVIEW_LINES, PREVIEW_CHARS = 3, 300

NONE_OPEN = "Nessun progetto aperto."
LIST_TITLE = "Progetti aperti:"
HIDDEN = "Lo stato del progetto è nell'app."
NO_CARD = "Il progetto non ha ancora una scheda."
NO_CODE_REPO = "Nessun repository di codice collegato: da qui non si continua."
STARTED = "Avviato: {name} continua il progetto. Ti scrivo qui quando ha finito."
REFUSED = "Non avviato: {reason}"


@dataclass(frozen=True)
class _Button:
    channel: str
    chat_id: str
    slug: str
    cli: Optional[str]
    expires: float


_buttons: Dict[str, _Button] = {}
_lock = threading.Lock()


def reset() -> None:
    """Dimentica i pulsanti mandati. Solo per i test."""
    with _lock:
        _buttons.clear()


def _token(channel: Channel, chat_id: str, slug: str, cli: Optional[str] = None) -> str:
    token = secrets.token_urlsafe(12)
    now = time.monotonic()
    with _lock:
        for key in [k for k, b in _buttons.items() if b.expires < now]:
            del _buttons[key]
        while len(_buttons) >= MAX_BUTTONS:
            del _buttons[next(iter(_buttons))]
        _buttons[token] = _Button(channel.id, str(chat_id), slug, cli, now + TTL_SECONDS)
    return token


def _button(channel: Channel, chat_id: str, token: str) -> Optional[_Button]:
    """Il pulsante, solo nella chat a cui è stato mandato e prima della scadenza."""
    with _lock:
        button = _buttons.get(token)
    if button is None or button.channel != channel.id or button.chat_id != str(chat_id) or button.expires < time.monotonic():
        return None
    return button


def _tag(text: str) -> flows.Tag:
    """Ciò che viene da un progetto l'hanno scritto persone e agenti: `internal`, di più se il testo lo dice."""
    return flows.join(flows.tag_of(flows.Label.INTERNAL, "progetto", untrusted=True),
                      detectors.tag_for(text, "messaggio"))


def _allowed(hub: Any, channel: Channel, thread_id: Optional[str], text: str, what: str) -> bool:
    tag = _tag(text)
    allowed = flows.can_flow(tag, channel.destination()).allowed
    hub._record(channel, thread_id, tag.label, "allow" if allowed else "deny", text, what=what)
    return allowed


def _project_link(hub: Any, slug: str) -> Optional[str]:
    base = hub._web_ui()
    return f"{base}/progetti/{slug}" if base else None


def _shorten(text: str, limit: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def list_projects(hub: Any, channel: Channel, chat_id: str) -> None:
    """I progetti non finiti, gli ultimi toccati prima, un pulsante per ciascuno."""
    rows = [p for p in service.list_projects()["projects"] if p["phase"] != "done"][:MAX_PROJECTS]
    if not rows:
        hub._reply(channel, chat_id, NONE_OPEN)
        return
    actions = []
    for position, row in enumerate(rows, start=1):
        title = _shorten(row["title"], LABEL_MAX)
        label = title if _allowed(hub, channel, row["thread_id"], title, "titolo di un progetto") else f"Progetto {position}"
        actions.append(Action("callback", label, f"{SHOW_PREFIX}{_token(channel, chat_id, row['slug'])}"))
    hub._deliver(channel, chat_id, OutgoingMessage([render.literal(LIST_TITLE, channel.capabilities)], actions,
                                                   stacked=True))


def _preview(card: cards.Card, heading: str) -> List[str]:
    lines = [line.strip() for line in card.section(heading).splitlines() if line.strip()][:PREVIEW_LINES]
    return [f"{heading}:", *(_shorten(line, PREVIEW_CHARS) for line in lines)] if lines else []


def _status_text(row: Dict[str, Any]) -> str:
    card = service.overview_card(row["slug"])
    lines = [row["title"], f"Fase: {names.PHASE_LABELS.get(row['phase'], row['phase'])}"]
    if card is None:
        lines.append(NO_CARD)
    else:
        holder, since = card.get("holder"), card.get("since")
        lines.append(f"In mano a: {holder}" + (f" (dal {since[:16].replace('T', ' ')})" if since else "")
                     if holder else "In mano a: nessuno")
    branch = (card.get("branch") if card else "") or row["code_branch"]
    if branch:
        lines.append(f"Ramo: {branch}")
    if card is not None:
        lines += [*_preview(card, cards.STATE), *_preview(card, cards.NEXT)]
    if not row["code_repo"]:
        lines.append(NO_CODE_REPO)
    return "\n".join(lines)


def _agents(channel: Channel, chat_id: str, row: Dict[str, Any]) -> List[Action]:
    """"Continua con <nome>" per ogni CLI accesa e disponibile."""
    snap = runtime_settings.snapshot("executors")
    if not row["code_repo"] or not ready(snap):
        return []
    disabled = snap.value("disabled_clis")
    return [Action("callback", f"Continua con {cli.name}", f"{GO_PREFIX}{_token(channel, chat_id, row['slug'], cli.id)}")
            for cli in clis.current() if cli.available and cli.id not in disabled]


def show(hub: Any, channel: Channel, chat_id: str, token: str, gone: str) -> Optional[str]:
    button = _button(channel, chat_id, token)
    row = store.get(button.slug) if button else None
    if row is None:
        return gone
    text = _status_text(row)
    actions = _agents(channel, chat_id, row)
    link = _project_link(hub, row["slug"])
    if not _allowed(hub, channel, row.get("thread_id"), text, "stato di un progetto"):
        text = HIDDEN if link else f"{HIDDEN} (nessun link configurato)"
    if link:
        actions.append(Action("open", "Apri nell'app"))
    hub._deliver(channel, chat_id, OutgoingMessage([render.literal(text, channel.capabilities)], actions, link,
                                                   stacked=True))
    return None


def go(hub: Any, channel: Channel, chat_id: str, token: str, gone: str, task_actions: Any) -> Optional[str]:
    """Avvia il lavoro dal pulsante: niente conferme di uscita, secondo lavoro o pubblicazione, che restano alla Web UI."""
    button = _button(channel, chat_id, token)
    if button is None or not button.cli or store.get(button.slug) is None:
        return gone
    try:
        task = service.continue_project(button.slug, button.cli, channel=channel.id, chat=str(chat_id))
    except ExecutorError as e:
        hub._notice(channel, chat_id, REFUSED.format(reason=e.message), None, link=_project_link(hub, button.slug))
        return None
    text = STARTED.format(name=clis.name(button.cli))
    ids = hub._deliver(channel, chat_id, OutgoingMessage([render.literal(text, channel.capabilities)], task_actions(task)))
    messages.remember(channel.id, chat_id, ids, task["task_id"])
    return None
