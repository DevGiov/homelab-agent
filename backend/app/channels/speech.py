"""Dalla risposta scritta al parlato: cosa si legge ad alta voce e in quali pezzi.

`spoken_text` toglie ciò che a voce non ha senso (segni del Markdown, indirizzi, emoji) e al posto di codice, tabelle e
grafici dice che sono nella chat. `speech_pieces` divide in frasi: la sintesi di un pezzo comincia mentre si ascolta quello
prima, e il primo è corto perché è quello che si aspetta in silenzio."""
import re
from typing import List

from app.channels.numbers_it import spell_numbers
from app.channels.render import _FENCE_OPEN, _IMAGE, _LINK, _TABLE_SEPARATOR, _closes, strip_markdown

MAX_CHARS = 6000  # circa sei minuti di voce; il resto si legge nella chat
FIRST_PIECE_CHARS = 90
PIECE_CHARS = 220

CODE_NOTE = "Il codice è nella chat."
TABLE_NOTE = "La tabella è nella chat."
CHART_NOTE = "Il grafico è nella chat."
REST_NOTE = "Il resto è nella chat."

_URL = re.compile(r"https?://\S+")
_BULLET = re.compile(r"^\s*(?:[-*+•]|\d+[.)])\s+")
_EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2190-\u21FF\u2300-\u27BF\u2B00-\u2BFF\uFE0F\u200D]")
_ENDS = re.compile(r"[.!?…:;,]$")
_SENTENCE = re.compile(r"(?<=[.!?…;:])\s+")


def _without_blocks(text: str) -> str:
    """Al posto di ogni blocco di codice, grafico e tabella una frase che dice dov'è."""
    lines, out, i = text.splitlines(), [], 0
    while i < len(lines):
        opened = _FENCE_OPEN.match(lines[i])
        if opened:
            language = (opened.group(3).strip().split() or [""])[0].lower()
            out.append(CHART_NOTE if language in ("chart", "mermaid") else CODE_NOTE)
            i += 1
            while i < len(lines) and not _closes(lines[i], opened.group(2)):
                i += 1
            i += 1
        elif "|" in lines[i] and i + 1 < len(lines) and "|" in lines[i + 1] and _TABLE_SEPARATOR.match(lines[i + 1]):
            out.append(TABLE_NOTE)
            while i < len(lines) and "|" in lines[i]:
                i += 1
        else:
            out.append(lines[i])
            i += 1
    return "\n".join(out)


def spoken_text(text: str) -> str:
    """Il testo da leggere: una riga per capoverso o voce di elenco, ognuna chiusa da un segno che fa fare la pausa."""
    text = _without_blocks(text)
    text = _LINK.sub(lambda m: "" if m.group(1) == m.group(2) else m.group(1), _IMAGE.sub("", text))
    out = []
    for line in strip_markdown(text).splitlines():
        line = _URL.sub("", _EMOJI.sub("", _BULLET.sub("", line)))
        line = re.sub(r"\s+", " ", line).strip()
        if re.search(r"\w", line):
            out.append(line if _ENDS.search(line) else line + ".")
    return "\n".join(out)


def _cut(text: str, size: int) -> List[str]:
    """Una frase più lunga di `size` si divide dopo una virgola, o almeno tra due parole."""
    pieces = []
    while len(text) > size:
        at = max(text.rfind(", ", size // 3, size) + 1, 0) or text.rfind(" ", 1, size)
        at = at if at > 0 else size
        pieces.append(text[:at].strip())
        text = text[at:].strip()
    return pieces + [text] if text else pieces


def speech_pieces(text: str, language: str = "") -> List[str]:
    """I pezzi da sintetizzare, in ordine. Le frasi brevi stanno insieme: un pezzo per ogni «Sì.» suona a scatti. In italiano (`language`) i numeri
    si scrivono in lettere, perché il modello li legga giusti."""
    spoken = spoken_text(text)
    if len(spoken) > MAX_CHARS:
        spoken = f"{spoken[:MAX_CHARS].rsplit(' ', 1)[0]}.\n{REST_NOTE}"
    if language == "it":
        spoken = "\n".join(spell_numbers(line) for line in spoken.splitlines())
    pieces: List[str] = []
    for sentence in _SENTENCE.split(spoken):
        for part in _cut(sentence.strip(), PIECE_CHARS if pieces else FIRST_PIECE_CHARS):
            # Il primo pezzo resta da solo appena basta a riempire la sintesi del secondo
            limit = PIECE_CHARS if len(pieces) > 1 else FIRST_PIECE_CHARS // 2
            if pieces and len(pieces[-1]) + len(part) < limit:
                pieces[-1] += f" {part}"
            else:
                pieces.append(part)
    return pieces
