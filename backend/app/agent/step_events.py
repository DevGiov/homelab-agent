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

La pagina del task (W17) mostra di ogni passo anche un'anteprima degli argomenti (`args_preview`, al massimo
`ARGS_PREVIEW_MAX` caratteri) e del risultato (`result_preview`, al massimo `RESULT_PREVIEW_MAX`), e la sua durata
(`duration_ms`, che mette la sessione quando vede finire un passo che ha visto iniziare). Le anteprime non hanno
un'etichetta propria: passano lo stesso controllo del riassunto (tag del turno unito a un'analisi dei segreti sul testo
intero, poi `can_flow` verso la Web UI) e, se non possono andarci, non ci sono. Né l'argomento né il risultato interi
vengono salvati. I canali non le usano: leggono solo `summary`.
"""
import json
from typing import Any, Dict, List, Mapping, Optional

from app.agent.stream_session import current_session_var
from app.core.text_utils import clean_synthesis_content
from app.security import detectors, flows
from app.security.approval_question import question
from app.security.flows import Destination, Label, Tag
from app.ui import blocks

SUMMARY_MAX = 160
# Una nota di avanzamento è una frase o due: oltre questo si accorcia
NOTE_MAX = 300
# Le anteprime di argomenti e risultato di un passo (W17): quanto basta per riconoscere la chiamata, non per rileggerla
ARGS_PREVIEW_MAX = 200
RESULT_PREVIEW_MAX = 300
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


def _preview(text: str, limit: int, reason: str, tag: Optional[Tag]) -> Optional[str]:
    """`text` a spazi normalizzati e accorciato a `limit`, o None se è vuoto o non può andare alla Web UI. Come per il
    riassunto: il controllo dei segreti guarda il testo intero, non il taglio."""
    text = " ".join(text.split())
    if not text:
        return None
    preview_tag = flows.join(tag, detectors.tag_for(text, reason, kinds=("secret",)))
    if not flows.can_flow(preview_tag, WEB_UI_DESTINATION).allowed:
        return None
    return text if len(text) <= limit else text[:limit - 1] + "…"


def args_preview(arguments: Optional[Mapping[str, Any]], tag: Optional[Tag] = None) -> Optional[str]:
    """Gli argomenti della chiamata come JSON compatto, al massimo `ARGS_PREVIEW_MAX` caratteri; None se non ce ne sono
    o se non possono andare alla Web UI. `tag`: con che dati sono stati scritti."""
    if not arguments:
        return None
    return _preview(json.dumps(dict(arguments), ensure_ascii=False, default=str), ARGS_PREVIEW_MAX, "argomenti", tag)


def result_preview(result: Any, tag: Optional[Tag] = None) -> Optional[str]:
    """Il risultato del tool in poche righe, al massimo `RESULT_PREVIEW_MAX` caratteri; None se è vuoto o non può andare
    alla Web UI. `tag`: l'unione del tag del turno e di quello intrinseco del risultato."""
    if result is None:
        return None
    text = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False, default=str)
    return _preview(text, RESULT_PREVIEW_MAX, "risultato", tag)


def emit_step(phase: str, index: int, tool: str, summary: str, ok: Optional[bool] = None, *,
              arguments: Optional[Mapping[str, Any]] = None, result: Any = None, tag: Optional[Tag] = None,
              result_tag: Optional[Tag] = None, images: Optional[int] = None) -> None:
    """Manda l'evento alla sessione del turno, se c'è. `arguments` (con `tag`) e `result` (con `tag` unito a `result_tag`)
    danno le anteprime della pagina del task; sono nell'evento solo se ci sono e possono andare alla Web UI. Gli eventi
    di inizio portano gli argomenti, quelli di fine argomenti e risultato (un passo ripreso dopo un'approvazione ha solo
    la fine). `images`: quante immagini ha restituito il tool, mai le immagini."""
    sess = current_session_var.get()
    if sess is None:
        return
    event: Dict[str, Any] = {"type": "step", "phase": phase, "index": index, "tool": tool, "summary": summary, "ok": ok}
    shown = args_preview(arguments, tag)
    if shown:
        event["args_preview"] = shown
    if phase == "end" and result is not None:
        seen = result_preview(blocks.for_model(result), flows.join(tag, result_tag))
        if seen:
            event["result_preview"] = seen
    if images:
        event["images"] = images
    sess.put(event)


def emit_plan(steps: List[str], nodes: List[Dict[str, Any]]) -> None:
    """Il piano in esecuzione con lo stato dei suoi passi, a ogni cambio. La sessione lo tiene per lo `sync`."""
    sess = current_session_var.get()
    if sess is not None:
        sess.put({"type": "plan", "plan_steps": steps, "plan_structure": {"nodes": nodes}})


def emit_approval(tool: str, arguments: Mapping[str, Any], message: str, request: Mapping[str, Any]) -> None:
    """Il turno si sta sospendendo su una richiesta: chi guarda la vede senza aspettare il `final`. `request`: id, anteprima
    del comando, motivo, scadenza e parere del revisore, come li dà il guardrail."""
    sess = current_session_var.get()
    if sess is not None:
        keys = ("request_id", "command_preview", "command_prefix", "risk_reason", "expires_at", "auto_review")
        sess.put({"type": "approval_required", "tool_name": tool, "arguments": dict(arguments), "message": message,
                  "question": question(tool, arguments, request.get("command_preview")),
                  **{key: request.get(key) for key in keys}})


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
