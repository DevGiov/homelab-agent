"""Gli eventi dei passi (T1_CONTRACT, punto 5): l'agent loop e il piano li emettono sulla sessione del turno.

`{"type": "step", "phase": "start"|"end", "index", "tool", "summary", "ok"}`. `summary` è al massimo di
`SUMMARY_MAX` caratteri e passa lo stesso controllo dei canali (`can_flow`), con il livello della Web UI: un riassunto
che conterrebbe un segreto si riduce al nome del tool. La sessione ne tiene `active_tool` ed `execution_trace` (ISS-34);
il lavoratore di un task li salva in `task_events`.

Il testo che il modello scrive insieme alle chiamate ai tool è la nota di avanzamento del passo (ISS-64):
`{"type": "progress", "text", "index"}`. Non è la risposta, che lo `content_reset` toglie dal messaggio. La sessione la
tiene per indice e la mette come `note` sugli eventi `step` di quel passo e sulla traccia; il lavoratore di un task la
salva con gli altri campi del passo. La nota non porta dati oltre a ciò che il modello ha scritto e passa lo stesso
controllo dei riassunti dei passi: con un segreto non esce.
"""
import json
from typing import Any, Mapping, Optional

from app.agent.stream_session import current_session_var
from app.core.text_utils import clean_synthesis_content
from app.security import detectors, flows
from app.security.flows import Destination, Label, Tag

SUMMARY_MAX = 160
# Una nota di avanzamento è una frase o due: oltre questo si accorcia
NOTE_MAX = 300
# La Web UI è dell'utente: riceve tutto tranne i segreti, che non escono mai
WEB_UI_DESTINATION = Destination("ui:web", "ui", Label.PRIVATE)


def _shorten(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= SUMMARY_MAX else text[:SUMMARY_MAX - 1] + "…"


def step_summary(tool: str, arguments: Optional[Mapping[str, Any]] = None, description: Optional[str] = None,
                 tag: Optional[Tag] = None) -> str:
    """La descrizione del passo (quella del piano) o il tool con gli argomenti, accorciata. `tag`: con che dati sono
    stati scritti gli argomenti."""
    if description:
        text = description
    else:
        args = json.dumps(dict(arguments or {}), ensure_ascii=False, default=str)
        text = f"{tool}({args[1:-1]})" if args != "{}" else tool
    text = _shorten(text)
    summary_tag = flows.join(tag, detectors.tag_for(text, "passo", kinds=("secret",)))
    if not flows.can_flow(summary_tag, WEB_UI_DESTINATION).allowed:
        return _shorten(tool)
    return text


def emit_step(phase: str, index: int, tool: str, summary: str, ok: Optional[bool] = None) -> None:
    """Manda l'evento alla sessione del turno, se c'è."""
    sess = current_session_var.get()
    if sess is None:
        return
    sess.put({"type": "step", "phase": phase, "index": index, "tool": tool, "summary": summary, "ok": ok})


def emit_content_reset() -> None:
    """Il testo già trasmesso del messaggio in corso va scartato (nuovo tentativo, pseudo-chiamata di tool): il contenuto
    riparte da zero, il ragionamento resta. La sessione ne azzera `partial_content`, per chi si riaggancia."""
    sess = current_session_var.get()
    if sess is not None:
        sess.put({"type": "content_reset"})


def progress_note(text: str, tag: Optional[Tag] = None) -> Optional[str]:
    """La nota di avanzamento dal testo scritto prima delle chiamate: spazi normalizzati, al massimo `NOTE_MAX` caratteri.
    `tag`: la sensibilità del turno quando il modello l'ha scritta; come per i riassunti dei passi, un testo che con
    quel tag non può andare alla Web UI (un segreto) non diventa nota. None se non resta testo."""
    note = " ".join(clean_synthesis_content(text or "").split())
    if not note:
        return None
    # Il controllo guarda il testo intero: un segreto a cavallo del taglio non esce a metà
    note_tag = flows.join(tag, detectors.tag_for(note, "nota", kinds=("secret",)))
    if not flows.can_flow(note_tag, WEB_UI_DESTINATION).allowed:
        return None
    return note if len(note) <= NOTE_MAX else note[:NOTE_MAX - 1].rstrip() + "…"


def emit_progress(text: str, index: int) -> None:
    """Manda la nota di avanzamento del passo `index` alla sessione del turno, se c'è."""
    sess = current_session_var.get()
    if sess is not None:
        sess.put({"type": "progress", "text": text, "index": index})
