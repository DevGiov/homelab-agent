"""Il blocco che `show_ui` disegna: lo schema chiuso dei componenti, i limiti dello schermo e il posto del blocco nella
traccia del turno. Il blocco viaggia nel risultato del passo di `show_ui`, come gli artefatti: la traccia è salvata con il
messaggio, con le sue versioni. Al modello non torna."""
import math
import uuid
from typing import Annotated, Any, Dict, List, Literal, Optional, Union

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, ValidationError, field_validator, model_validator

from app.ui.surfaces import SHOW_UI, Surface

VERSION = 1
BLOCK_KEY = "ui_block"
# Il segno del server su un blocco scritto in un turno con contenuto non attendibile: non arriva al client
UNTRUSTED_KEY = "untrusted"
SHOWN = "Mostrato. Ora una o due frasi, senza titoli né elenchi: solo ciò che lo schermo non dice già."
MAX_ERRORS = 5


def _as_text(value: Any) -> Any:
    """Un numero dove si aspetta un testo breve diventa testo: i modelli lo mandano spesso così."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return f"{value:g}" if isinstance(value, float) and math.isfinite(value) else str(value)
    return value.strip() if isinstance(value, str) else value


def _blank_is_none(value: Any) -> Any:
    value = _as_text(value)
    return None if value == "" else value


Short = Annotated[str, BeforeValidator(_as_text), Field(min_length=1)]
Maybe = Annotated[Optional[str], BeforeValidator(_blank_is_none)]
Number = Annotated[float, Field(allow_inf_nan=False)]
Tone = Literal["neutral", "good", "warning", "bad"]


class _Closed(BaseModel):
    """Schema chiuso: il modello non sceglie HTML, stile, indirizzi né altro che non sia qui."""
    model_config = ConfigDict(extra="forbid")


class NumberPart(_Closed):
    type: Literal["number"]
    value: Short
    label: Short
    unit: Maybe = None
    note: Maybe = None
    tone: Optional[Tone] = None


class TextPart(_Closed):
    type: Literal["text"]
    text: Short
    heading: Maybe = None


class ProgressPart(_Closed):
    type: Literal["progress"]
    label: Short
    value: Number
    max: Annotated[float, Field(gt=0, allow_inf_nan=False)]
    unit: Maybe = None
    tone: Optional[Tone] = None


class ListItem(_Closed):
    label: Short
    value: Maybe = None
    note: Maybe = None


class ListPart(_Closed):
    type: Literal["list"]
    items: Annotated[List[ListItem], Field(min_length=1)]
    heading: Maybe = None


class Point(_Closed):
    x: Short
    y: Optional[Number]


class ChartPart(_Closed):
    type: Literal["chart"]
    kind: Literal["line", "bar"]
    label: Short
    points: Annotated[List[Point], Field(min_length=1)]
    unit: Maybe = None


class ImagePart(_Closed):
    type: Literal["image"]
    artifact_id: Annotated[str, Field(pattern=r"^art_[A-Za-z0-9_-]{1,64}$")]
    alt: Short


class Option(_Closed):
    id: Annotated[str, BeforeValidator(_as_text), Field(min_length=1, max_length=32)]
    label: Short


class ChoicePart(_Closed):
    type: Literal["choice"]
    options: Annotated[List[Option], Field(min_length=1)]
    question: Maybe = None

    @field_validator("options")
    @classmethod
    def _distinct(cls, options: List[Option]) -> List[Option]:
        if len({o.id for o in options}) != len(options):
            raise ValueError("gli id delle opzioni devono essere diversi")
        return options


# Ciò che può stare in un riquadro: né un altro `grid` né una `choice`
Tile = Annotated[Union[NumberPart, TextPart, ProgressPart, ListPart, ChartPart], Field(discriminator="type")]


class GridPart(_Closed):
    type: Literal["grid"]
    items: Annotated[List[Tile], Field(min_length=1)]


Component = Annotated[Union[NumberPart, TextPart, ProgressPart, ListPart, ChartPart, ImagePart, ChoicePart, GridPart],
                      Field(discriminator="type")]


class Interface(_Closed):
    components: Annotated[List[Component], Field(min_length=1)]
    spoken: Short
    title: Maybe = None

    @model_validator(mode="after")
    def _one_choice_last(self) -> "Interface":
        choices = [i for i, part in enumerate(self.components) if part.type == "choice"]
        if choices and choices != [len(self.components) - 1]:
            raise ValueError("al massimo una `choice`, e in fondo")
        return self


class BlockError(ValueError):
    """Il blocco non si disegna: il messaggio dice al modello cosa cambiare."""


def _over(part: Any, surface: Surface, where: str, problems: List[str]) -> None:
    def text(field: str, value: Optional[str], limit: Optional[str] = None, at: str = where) -> None:
        most = surface.chars[limit or field]
        if value is not None and len(value) > most:
            problems.append(f"{at}.{field}: {len(value)} caratteri, al massimo {most}")

    def count(what: str, found: int, most: int) -> None:
        if found > most:
            problems.append(f"{where}: {found} {what}, al massimo {most}")

    if part.type not in surface.types:
        problems.append(f"{where}: `{part.type}` non c'è su questo schermo")
        return
    if part.type == "number":
        for field in ("value", "label", "unit", "note"):
            text(field, getattr(part, field))
    elif part.type == "text":
        text("heading", part.heading)
        text("text", part.text)
        count("righe", part.text.count("\n") + 1, surface.text_lines)
    elif part.type == "progress":
        text("label", part.label)
        text("unit", part.unit)
    elif part.type == "list":
        text("heading", part.heading)
        count("voci", len(part.items), surface.list_items)
        for i, item in enumerate(part.items):
            at = f"{where}.items[{i}]"
            text("label", item.label, "item_label", at)
            text("value", item.value, "item_value", at)
            text("note", item.note, "note", at)
    elif part.type == "chart":
        text("label", part.label)
        text("unit", part.unit)
        if part.kind not in surface.chart_kinds:
            problems.append(f"{where}: un grafico `{part.kind}` non c'è su questo schermo")
        count("punti", len(part.points), surface.points)
        for i, point in enumerate(part.points):
            text("x", point.x, at=f"{where}.points[{i}]")
    elif part.type == "image":
        text("alt", part.alt)
    elif part.type == "choice":
        text("question", part.question)
        count("pulsanti", len(part.options), surface.choices)
        for i, option in enumerate(part.options):
            text("label", option.label, "option", f"{where}.options[{i}]")
    elif part.type == "grid":
        count("riquadri", len(part.items), surface.grid_items)
        for i, tile in enumerate(part.items):
            _over(tile, surface, f"{where}.items[{i}]", problems)


def _prune(value: Any) -> Any:
    """Senza i campi vuoti; `y` nullo resta, è un punto senza valore."""
    if isinstance(value, dict):
        return {k: _prune(v) for k, v in value.items() if v is not None or k == "y"}
    return [_prune(v) for v in value] if isinstance(value, list) else value


def build(args: Dict[str, Any], surface: Surface) -> Dict[str, Any]:
    """Il blocco da salvare e disegnare, o `BlockError`. Oltre i limiti non si taglia niente: decide il modello cosa togliere."""
    try:
        ui = Interface.model_validate(args or {})
    except ValidationError as e:
        errors = [f"{'.'.join(str(p) for p in err['loc']) or 'blocco'}: {err['msg']}" for err in e.errors()[:MAX_ERRORS]]
        raise BlockError(f"Blocco non valido: {'; '.join(errors)}") from e
    problems: List[str] = []
    for field, value in (("title", ui.title), ("spoken", ui.spoken)):
        if value is not None and len(value) > surface.chars[field]:
            problems.append(f"{field}: {len(value)} caratteri, al massimo {surface.chars[field]}")
    if len(ui.components) > surface.components:
        problems.append(f"{len(ui.components)} componenti, al massimo {surface.components}")
    for i, part in enumerate(ui.components):
        _over(part, surface, f"components[{i}]", problems)
    if problems:
        raise BlockError(f"Troppo per questo schermo, accorcia e richiama show_ui: {'; '.join(problems[:MAX_ERRORS])}")
    return _prune({"id": f"ui_{uuid.uuid4().hex[:16]}", "version": VERSION, "surface": surface.name, "title": ui.title,
                   "spoken": ui.spoken, "components": [part.model_dump() for part in ui.components]})


def image_ids(block: Dict[str, Any]) -> List[str]:
    return [part["artifact_id"] for part in block["components"] if part["type"] == "image"]


def has_block(result: Any) -> bool:
    return isinstance(result, dict) and isinstance(result.get(BLOCK_KEY), dict)


def for_model(result: Any) -> Any:
    """Il risultato come lo legge il modello: senza il blocco che ha appena scritto lui."""
    return {k: v for k, v in result.items() if k != BLOCK_KEY} if has_block(result) else result


def mark_untrusted(result: Any) -> None:
    if has_block(result):
        result[BLOCK_KEY][UNTRUSTED_KEY] = True


def stored_blocks(trace: Any) -> List[Dict[str, Any]]:
    """I blocchi di una traccia, con i segni del server. Solo dai passi di `show_ui` riusciti."""
    blocks: Dict[str, Dict[str, Any]] = {}
    for step in trace if isinstance(trace, list) else []:
        if isinstance(step, dict) and step.get("tool_name") == SHOW_UI and has_block(step.get("result")):
            block = step["result"][BLOCK_KEY]
            blocks[str(block.get("id"))] = block
    return list(blocks.values())


def public(blocks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [{k: v for k, v in block.items() if k != UNTRUSTED_KEY} for block in blocks]


def screen_note(blocks: List[Dict[str, Any]]) -> str:
    """Come l'agente rilegge ciò che ha mostrato: senza, un turno dopo non saprebbe a cosa risponde una scelta."""
    lines = []
    for block in blocks:
        options = [o["label"] for part in block.get("components", []) if part.get("type") == "choice" for o in part["options"]]
        shown = f" Pulsanti: {' | '.join(options)}" if options else ""
        lines.append(f"[Mostrato a schermo: {block.get('spoken', '')}{shown}]")
    return "\n".join(lines)


def with_screen_note(text: str, blocks: List[Dict[str, Any]]) -> str:
    return "\n".join(part for part in (text, screen_note(blocks)) if part)
