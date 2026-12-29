"""Gli schermi su cui si disegna un blocco: i limiti di ognuno (docs/mobile/MOBILE_DESIGN.md, 3) e lo schermo del turno in
corso. Lo decide il server dal canale del turno, mai il modello né il client."""
import contextvars
from dataclasses import asdict, dataclass, replace
from typing import Any, Dict, Mapping, Optional, Tuple

SHOW_UI = "show_ui"
NO_SCREEN = "Qui non c'è uno schermo su cui disegnare: rispondi a parole."


@dataclass(frozen=True)
class Surface:
    name: str
    types: Tuple[str, ...]
    components: int
    list_items: int
    choices: int
    grid_items: int
    points: int
    chart_kinds: Tuple[str, ...]
    text_lines: int
    # Lunghezza massima di ogni testo, in caratteri
    chars: Mapping[str, int]


_BASE_TYPES = ("number", "text", "progress", "list", "chart", "choice")

WATCH = Surface(
    name="watch", types=_BASE_TYPES, components=3, list_items=4, choices=3, grid_items=0, points=24,
    chart_kinds=("line",), text_lines=3,
    chars={"title": 24, "heading": 24, "label": 24, "value": 8, "unit": 6, "note": 32, "text": 90, "item_label": 24,
           "item_value": 10, "question": 40, "option": 16, "x": 8, "alt": 80, "spoken": 240},
)
PHONE = Surface(
    name="phone", types=(*_BASE_TYPES, "image"), components=6, list_items=10, choices=5, grid_items=0, points=60,
    chart_kinds=("line", "bar"), text_lines=12,
    chars={"title": 60, "heading": 60, "label": 40, "value": 16, "unit": 12, "note": 80, "text": 400, "item_label": 48,
           "item_value": 20, "question": 100, "option": 32, "x": 16, "alt": 120, "spoken": 240},
)
# Un tablet o un monitor in casa: le voci di un elenco stanno su due colonne, i riquadri affiancati ci sono solo qui
PANEL = replace(PHONE, name="panel", types=(*PHONE.types, "grid"), components=8, list_items=12, choices=6, grid_items=6,
                points=100)
# La Web UI ha i limiti del telefono, con i riquadri affiancati fino a 4
WEB = replace(PHONE, name="web", types=(*PHONE.types, "grid"), grid_items=4)

SURFACES: Dict[str, Surface] = {s.name: s for s in (WATCH, PHONE, PANEL, WEB)}

# Lo schermo del turno in corso. None (il default): non ce n'è uno, e `show_ui` non c'è
surface_var: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("ui_surface", default=None)


def surface_of(channel: Optional[str], device: Optional[Mapping[str, Any]] = None) -> Optional[str]:
    """Lo schermo di un turno: solo la Web UI (nessun canale) ne ha uno. Telegram, una chiamata e i dispositivi no."""
    return WEB.name if channel is None and not device else None


def current() -> Optional[Surface]:
    return SURFACES.get(surface_var.get() or "")


def refusal(tool_name: str) -> Optional[str]:
    """Perché `show_ui` non c'è in questo turno, o None. Vale per il catalogo e per l'esecuzione."""
    return NO_SCREEN if tool_name == SHOW_UI and current() is None else None


def describe() -> Dict[str, Any]:
    """I limiti per il client (l'anteprima «Mostra come»)."""
    return {name: asdict(surface) for name, surface in SURFACES.items()}
