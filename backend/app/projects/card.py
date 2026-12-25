"""La scheda di un progetto, `scheda.md` (docs/tasks/T7_1_CONTRACT.md, 3.4): chi ha il lavoro, su quale ramo, a che punto è.

Il formato: una testata di righe `chiave: valore` tra due `---` (non è YAML), poi il titolo e le sezioni `## ...`. Chiavi e
sezioni sconosciute si conservano, una scheda senza testata si legge lo stesso. `parse` e `render` sono inversi su una
scheda scritta da `render`. Qui non c'è I/O: leggere e scrivere il file è di `app.projects.service`.
"""
import re
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Dict, List, Optional, Tuple

FILE = "scheda.md"
KEYS = ("repo", "branch", "holder", "since", "updated", "updated_by")
GOAL, STATE, NEXT, DECISIONS, CHECKS, TRAPS, HISTORY = ("Obiettivo", "Stato", "Prossimi passi", "Decisioni", "Verifica",
                                                        "Trappole", "Storia")
SECTIONS = (GOAL, STATE, NEXT, DECISIONS, CHECKS, TRAPS, HISTORY)
# Le sezioni che un rapporto può aggiornare
REPORT = (STATE, NEXT, DECISIONS)
# `holder` di un lavoro di un agente
SERVER = "server"
# Di una sezione presa da un rapporto resta al massimo questo
SECTION_MAX = 4000

_HEADER_LINE = re.compile(r"^([A-Za-z_][A-Za-z0-9_-]*)\s*:\s*(.*)$")
_SECTION = re.compile(r"^##[ \t]+(.+?)[ \t]*$")
_HEADING = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t#]*$")
_FENCE = re.compile(r"^ {0,3}(```|~~~)")


@dataclass(frozen=True)
class Card:
    # (chiave, valore) in ordine; una riga della testata senza `:` ha la chiave vuota
    meta: Tuple[Tuple[str, str], ...] = ()
    preamble: str = ""  # tutto ciò che sta prima della prima sezione (il titolo)
    sections: Tuple[Tuple[str, str], ...] = ()  # (titolo, testo)

    def get(self, key: str) -> str:
        return next((value for name, value in self.meta if name == key), "")

    def section(self, heading: str) -> str:
        return next((body for name, body in self.sections if name.casefold() == heading.casefold()), "")


def _trim(lines: List[str]) -> str:
    """Il testo senza le righe vuote in cima e in fondo."""
    while lines and not lines[0].strip():
        lines = lines[1:]
    while lines and not lines[-1].strip():
        lines = lines[:-1]
    return "\n".join(lines)


def _lines(text: str) -> List[str]:
    return text.replace("\r\n", "\n").replace("\r", "\n").split("\n")


def _outside_fences(lines: List[str]) -> List[bool]:
    """Per ogni riga, se sta fuori da un blocco di codice (lì un `#` non è un titolo)."""
    outside, fence = [], None
    for line in lines:
        mark = _FENCE.match(line)
        outside.append(fence is None and mark is None)
        if mark:
            if fence is None:
                fence = mark.group(1)
            elif mark.group(1) == fence:
                fence = None
    return outside


def _open_fence(lines: List[str]) -> Optional[str]:
    fence = None
    for line in lines:
        mark = _FENCE.match(line)
        if mark:
            fence = mark.group(1) if fence is None else (None if mark.group(1) == fence else fence)
    return fence


def parse(text: str) -> Card:
    lines = _lines((text or "").lstrip("\ufeff"))
    meta: List[Tuple[str, str]] = []
    if lines and lines[0].strip() == "---":
        end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
        if end is not None:
            for line in lines[1:end]:
                found = _HEADER_LINE.match(line)
                if found:
                    meta.append((found.group(1), found.group(2).strip()))
                elif line.strip():
                    meta.append(("", line))
            lines = lines[end + 1:]
    outside = _outside_fences(lines)
    starts = [(i, _SECTION.match(line).group(1)) for i, line in enumerate(lines) if outside[i] and _SECTION.match(line)]
    preamble = _trim(lines[:starts[0][0]] if starts else lines)
    sections = []
    for position, (start, heading) in enumerate(starts):
        end = starts[position + 1][0] if position + 1 < len(starts) else len(lines)
        sections.append((heading, _trim(lines[start + 1:end])))
    return Card(tuple(meta), preamble, tuple(sections))


def render(card: Card) -> str:
    parts = []
    if card.meta:
        header = [f"{key}: {value}".rstrip() if key else value for key, value in card.meta]
        parts.append("\n".join(["---", *header, "---"]))
    body = [card.preamble] if card.preamble else []
    body += [f"## {heading}\n\n{text}" if text else f"## {heading}" for heading, text in card.sections]
    if body:
        parts.append("\n\n".join(body))
    return "\n".join(parts) + "\n" if parts else ""


# --- I cambi ------------------------------------------------------------------------------------------

def with_meta(card: Card, **values: str) -> Card:
    """Le chiavi indicate cambiano al loro posto; quelle che mancano si aggiungono in fondo alla testata."""
    values = {key: " ".join(str(value).split()) for key, value in values.items()}
    meta = [(key, values.get(key, value) if key else value) for key, value in card.meta]
    present = {key for key, _ in meta}
    meta += [(key, values[key]) for key in sorted(values, key=lambda k: KEYS.index(k) if k in KEYS else len(KEYS))
             if key not in present]
    return replace(card, meta=tuple(meta))


def with_section(card: Card, heading: str, text: str) -> Card:
    """La sezione con il testo nuovo; se manca nasce al suo posto tra quelle previste."""
    sections = list(card.sections)
    names = [name.casefold() for name, _ in sections]
    if heading.casefold() in names:
        position = names.index(heading.casefold())
        sections[position] = (sections[position][0], text)
    else:
        order = [s.casefold() for s in SECTIONS]
        rank = order.index(heading.casefold()) if heading.casefold() in order else len(order)
        position = next((i for i, name in enumerate(names) if name in order and order.index(name) > rank), len(sections))
        sections.insert(position, (heading, text))
    return replace(card, sections=tuple(sections))


def safe_text(text: str, limit: int = SECTION_MAX) -> str:
    """Un testo scritto da altri, da mettere in una sezione senza rompere la scheda: i titoli di primo e secondo livello
    scendono al terzo, un blocco di codice lasciato aperto si chiude, la lunghezza ha un tetto."""
    text = text or ""
    if len(text) > limit:
        text = text[:limit].rstrip() + "\n…"
    lines = _lines(text)
    outside = _outside_fences(lines)
    lines = [re.sub(r"^#{1,2}(?=[ \t])", "###", line) if outside[i] else line for i, line in enumerate(lines)]
    fence = _open_fence(lines)
    if fence:
        lines.append(fence)
    return _trim(lines)


def new(title: str, goal: str, repo: str, branch: str, now: datetime) -> Card:
    """La scheda di un progetto che non ne ha una: libera, con l'obiettivo e il repository collegato."""
    card = Card(preamble=f"# {' '.join(title.split())}",
                sections=tuple((s, safe_text(goal) if s == GOAL else "") for s in SECTIONS))
    return touched(with_meta(card, repo=repo or "", branch=branch or "", holder="", since=""), now)


def stamp(now: datetime) -> str:
    return now.replace(microsecond=0).isoformat()


def touched(card: Card, now: datetime) -> Card:
    return with_meta(card, updated=stamp(now), updated_by=SERVER)


def noted(card: Card, now: datetime, text: str) -> Card:
    """Una riga in fondo alla storia: `- AAAA-MM-GG HH:MM, server: testo.`"""
    line = f"- {now:%Y-%m-%d %H:%M}, {SERVER}: {' '.join(text.split()).rstrip('.')}."
    before = card.section(HISTORY)
    return touched(with_section(card, HISTORY, f"{before}\n{line}" if before else line), now)


def taken(card: Card, now: datetime) -> Card:
    """Un agente del server ha il lavoro in mano. Se l'aveva già, `since` resta quello di prima."""
    since = card.get("since") if card.get("holder") == SERVER and card.get("since") else stamp(now)
    return touched(with_meta(card, holder=SERVER, since=since), now)


def released(card: Card, now: datetime) -> Card:
    """Il lavoro è libero; se l'ha preso intanto un'altra macchina resta suo."""
    if card.get("holder") != SERVER:
        return card
    return touched(with_meta(card, holder="", since=""), now)


def report_sections(report: str) -> Dict[str, str]:
    """Le sezioni `Stato`, `Prossimi passi` e `Decisioni` di un rapporto, a qualunque livello di titolo e con qualunque
    maiuscola. Una sezione arriva al titolo dello stesso livello o più alto; le altre parti del rapporto non contano."""
    lines = _lines(report or "")
    outside = _outside_fences(lines)
    wanted = {name.casefold(): name for name in REPORT}
    found: Dict[str, List[str]] = {}
    current: Optional[List[str]] = None
    level = 0
    for i, line in enumerate(lines):
        heading = _HEADING.match(line) if outside[i] else None
        if heading:
            name = wanted.get(heading.group(2).strip().strip("*_").strip().rstrip(":").strip().casefold())
            if name:
                current, level = found.setdefault(name, []), len(heading.group(1))
                continue
            if current is not None and len(heading.group(1)) <= level:
                current = None
        if current is not None:
            current.append(line)
    return {name: text for name, text in ((n, safe_text(_trim(body))) for n, body in found.items()) if text}


def reported(card: Card, now: datetime, sections: Dict[str, str]) -> Card:
    """`Stato` e `Prossimi passi` presi dal rapporto, le sue decisioni in coda a quelle di prima."""
    for heading in (STATE, NEXT):
        if sections.get(heading):
            card = with_section(card, heading, sections[heading])
    decisions, before = sections.get(DECISIONS), card.section(DECISIONS)
    if decisions and decisions not in before:
        card = with_section(card, DECISIONS, f"{before}\n{decisions}" if before else decisions)
    return touched(card, now)
