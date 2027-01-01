"""Le immagini nel risultato di un tool (di un server MCP o `inspect_image`): arrivano al chiamante senza entrare nel dizionario del risultato.

`ResultWithImages` è il risultato di sempre con le immagini in un attributo. Chi lo serializza o lo copia (log, audit,
eventi, traccia, database, stato di un turno sospeso) vede solo il dizionario: i pixel li ha solo chi chiama `take`, cioè
l'agent loop (app.agent.tool_images). Per gli altri chiamanti (avvisi, automazioni, piani) si perdono, come prima.
"""
import contextvars
import json
from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, NamedTuple, Optional, Tuple

# Quante immagini si tengono di un risultato e quanto testo base64, per immagine e in tutto: vengono da fuori
MAX_IMAGES = 10
MAX_IMAGE_CHARS = 12_000_000
MAX_TOTAL_CHARS = 40_000_000


class RawImages(NamedTuple):
    data: Tuple[str, ...]  # base64, come l'ha mandato il server: ancora da controllare
    skipped: int  # oltre i limiti


NO_IMAGES = RawImages((), 0)


class Looker(NamedTuple):
    """Chi esegue il tool guarderà da sé le immagini del risultato (`take`), con questo modello."""
    model: Optional[str]


_looker: contextvars.ContextVar[Optional[Looker]] = contextvars.ContextVar("tool_images_looker", default=None)


@contextmanager
def looked_at_by(model: Optional[str]) -> Iterator[None]:
    token = _looker.set(Looker(model))
    try:
        yield
    finally:
        _looker.reset(token)


def looker() -> Optional[Looker]:
    """None se chi ha chiamato il tool perderebbe le immagini: allora serve una descrizione."""
    return _looker.get()


# Quante immagini sono arrivate con un passo: nella traccia salvata, negli eventi e nella nota della conversazione
TRACE_KEY = "images"
NOTE_ARGS_CHARS = 120


class ResultWithImages(dict):
    """Un risultato con le immagini a parte. Una copia, anche quella di `pickle`, è un dizionario senza immagini."""

    def __init__(self, value: Dict[str, Any], images: RawImages):
        super().__init__(value)
        self.images = images

    def __reduce_ex__(self, protocol: Any):
        return dict, (dict(self),)


def with_images(value: Dict[str, Any], blocks: Any) -> Dict[str, Any]:
    """`value` con le immagini dei blocchi `image` della risposta MCP; `value` com'è se non ce ne sono."""
    kept: List[str] = []
    total = skipped = 0
    for block in blocks or []:
        if getattr(block, "type", None) != "image":
            continue
        data = getattr(block, "data", None)
        size = len(data) if isinstance(data, str) else 0
        if not size or size > MAX_IMAGE_CHARS or len(kept) >= MAX_IMAGES or total + size > MAX_TOTAL_CHARS:
            skipped += 1
            continue
        kept.append(data)
        total += size
    return ResultWithImages(value, RawImages(tuple(kept), skipped)) if kept or skipped else value


def with_image(value: Dict[str, Any], data: str) -> Dict[str, Any]:
    """`value` con una sola immagine (base64) preparata da noi."""
    return ResultWithImages(value, RawImages((data,), 0))


def count(result: Any) -> int:
    """Quante immagini ha restituito il tool, comprese quelle oltre i limiti."""
    return len(result.images.data) + result.images.skipped if isinstance(result, ResultWithImages) else 0


def take(result: Any) -> RawImages:
    """Le immagini del risultato, che le lascia: una volta sola."""
    if not isinstance(result, ResultWithImages):
        return NO_IMAGES
    images, result.images = result.images, NO_IMAGES
    return images


def arrived(trace: Any) -> List[Tuple[str, int]]:
    """Le chiamate di una traccia che hanno restituito immagini, con quante."""
    found = []
    for step in trace if isinstance(trace, list) else []:
        count = step.get(TRACE_KEY) if isinstance(step, dict) else None
        if isinstance(count, int) and count > 0:
            args = json.dumps(step.get("args") or {}, ensure_ascii=False, default=str)
            found.append((f"{step.get('tool_name')}({args if len(args) <= NOTE_ARGS_CHARS else args[:NOTE_ARGS_CHARS] + '…'})", count))
    return found


def with_images_note(text: str, calls: List[Tuple[str, int]]) -> str:
    """Come l'agente rilegge una risposta scritta con delle immagini: non le ha più, e senza la nota non saprebbe che
    c'erano."""
    if not calls:
        return text
    listed = "; ".join(f"{count} da {call}" for call, count in calls)
    return (f"{text}\n[Immagini arrivate dagli strumenti per questa risposta: {listed}. Non sono più allegate: resta ciò che ne è "
            "stato scritto; per riguardarle va richiamato lo strumento.]")
