"""Il contesto di una conversazione (W23): riassunto, "Compatta ora", modifica e azzeramento del riassunto, nuova chat dal
riassunto. Il misuratore e le note di ripiegamento si leggono da `GET /v1/threads/{id}/context`.

Una conversazione in incognito non salva né messaggi né riassunto: le azioni rispondono 409 `incognito` (il client lo
dice con `incognito: true`) o, se il thread non ha nulla di salvato, 409 `no_conversation`.
"""
import logging
import time
from typing import Any, Dict, Optional

from fastapi import APIRouter, Body, Depends, HTTPException
from pydantic import BaseModel, Field

from app.agent import context_usage
from app.agent.nodes import retrieve_memory
from app.api import agent_runner
from app.api.deps import verify_api_key
from app.llm import providers
from app.memory import chat_modes, context_config, thread_store
from app.security import detectors
from app.security.flows import Label

logger = logging.getLogger("api")

router = APIRouter(tags=["threads"], dependencies=[Depends(verify_api_key)])

MAX_SUMMARY_CHARS = 20_000


class ContextAction(BaseModel):
    """Il corpo facoltativo delle azioni: `incognito` dice che la conversazione è in incognito (nulla di salvato)."""
    incognito: bool = False


class SummaryEdit(BaseModel):
    summary: str = Field(max_length=MAX_SUMMARY_CHARS)
    incognito: bool = False


def _error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message})


def _iso(timestamp: Optional[str]) -> Optional[str]:
    """`YYYY-MM-DD HH:MM:SS` (UTC, di SQLite) in ISO con la Z."""
    return timestamp.replace(" ", "T") + "Z" if timestamp and "T" not in timestamp else timestamp


def _current_summary(thread_id: str, history: list) -> tuple:
    """(riassunto, messaggi coperti) validi: un riassunto che copre più messaggi di quelli che ci sono è superato."""
    summary, covered = thread_store.get_summary(thread_id)
    return ("", 0) if covered > len(history) else (summary, covered)


def context_view(thread_id: str) -> Dict[str, Any]:
    """Lo stato del contesto di una conversazione: riassunto, messaggi non riassunti, impostazioni, note di ripiegamento."""
    history = thread_store.get_history(thread_id)
    summary, covered = _current_summary(thread_id, history)
    autocompact, threshold = context_config.autocompact_settings()
    return {
        "thread_id": thread_id,
        "summary": {
            "text": summary,
            "covered": covered,
            "updated_at": _iso(thread_store.get_summary_updated_at(thread_id)),
            "sensitivity": thread_store.get_summary_sensitivity(thread_id),
        } if summary else None,
        "messages": len(history),
        "unsummarized": len(history) - covered,
        "keep": retrieve_memory.MANUAL_KEEP,
        "autocompact": {"enabled": autocompact, "threshold": threshold},
        "compactions": thread_store.get_compactions(thread_id),
    }


def _require_conversation(thread_id: str, incognito: bool) -> list:
    """La cronologia della conversazione; 409 se è in incognito o non ha nulla di salvato."""
    if incognito:
        raise _error(409, "incognito", "Una conversazione in incognito non ha un riassunto.")
    history = thread_store.get_history(thread_id)
    if not history:
        raise _error(409, "no_conversation", "La conversazione non ha messaggi salvati.")
    return history


@router.get("/v1/threads/{thread_id}/context")
def get_context(thread_id: str):
    return context_view(thread_id)


@router.post("/v1/threads/{thread_id}/compact")
def compact(thread_id: str, req: ContextAction = Body(default_factory=ContextAction)):
    """"Compatta ora": ripiega nel riassunto tutti i messaggi tranne gli ultimi `MANUAL_KEEP`, con il modello della
    conversazione e lo stesso codice del ripiegamento automatico. Con un turno in corso 409 `turn_in_progress`."""
    history = _require_conversation(thread_id, req.incognito)
    if agent_runner.thread_has_active_turn(thread_id):
        raise _error(409, "turn_in_progress", "La conversazione sta lavorando: aspetta la fine del turno.")
    provider, model = thread_store.get_thread_model(thread_id)
    before = len(thread_store.get_compactions(thread_id))
    try:
        with providers.use_provider(provider):
            window = context_usage.window_for_turn(model)
            result = retrieve_memory.compact_thread(thread_id, model, window)
    except providers.ProviderUnavailableError as e:
        raise _error(409, "provider_unavailable", str(e)) from e
    except Exception as e:
        logger.warning(f"Compattazione del thread '{thread_id}' non riuscita: {e}")
        raise _error(502, "summary_failed", "Il modello non ha riassunto la conversazione.") from e
    if result["failed"]:
        raise _error(502, "summary_failed", "Il modello non ha risposto: la conversazione non è stata riassunta.")
    notes = thread_store.get_compactions(thread_id)
    note = notes[-1] if len(notes) > before else None
    return {"compacted": result["folded"] > 0, "folded": result["folded"], "covered": result["covered"],
            "summary": result["summary"], "compaction": note, "messages": len(history), "context": context_view(thread_id)}


def _edited_label(thread_id: str, text: str) -> Optional[str]:
    """L'etichetta del riassunto dopo una modifica: quella salvata, alzata a quella della conversazione e a quella che i
    rilevatori trovano nel testo. Mai più bassa di prima. Un segreto nel testo non si salva (422)."""
    stored = thread_store.get_summary_sensitivity(thread_id)
    detected = detectors.tag_for(text, "riassunto", retrieve_memory._person_names() or []).label
    if detected >= Label.SECRET:
        raise _error(422, "secret_in_summary", "Il riassunto contiene un segreto (chiave, password): toglilo prima di salvare.")
    labels = [detected]
    if stored:
        labels.append(Label.parse(stored, Label.PRIVATE))
    conversation = thread_store.thread_label(thread_id)
    if conversation:
        labels.append(Label.parse(conversation, Label.PRIVATE))
    label = max(labels)
    return None if stored is None and label == Label.PUBLIC else label.key


@router.put("/v1/threads/{thread_id}/summary")
def edit_summary(thread_id: str, req: SummaryEdit):
    """Salva il riassunto modificato dall'utente. Copre gli stessi messaggi di prima; l'etichetta non scende."""
    history = _require_conversation(thread_id, req.incognito)
    summary, covered = _current_summary(thread_id, history)
    if not summary:
        raise _error(409, "no_summary", "La conversazione non ha ancora un riassunto.")
    text = req.summary.strip()
    if not text:
        raise _error(422, "empty_summary", "Il riassunto non può essere vuoto: per toglierlo usa \"Azzera\".")
    thread_store.save_summary(thread_id, text, covered, _edited_label(thread_id, text))
    return context_view(thread_id)


@router.delete("/v1/threads/{thread_id}/summary")
def reset_summary(thread_id: str, incognito: bool = False):
    """Toglie il riassunto: i messaggi che copriva tornano nella finestra (il turno dopo può ripiegarli di nuovo)."""
    _require_conversation(thread_id, incognito)
    if agent_runner.thread_has_active_turn(thread_id):
        raise _error(409, "turn_in_progress", "La conversazione sta lavorando: aspetta la fine del turno.")
    thread_store.clear_summary(thread_id)
    return context_view(thread_id)


@router.post("/v1/threads/{thread_id}/new-from-summary")
def new_from_summary(thread_id: str, req: ContextAction = Body(default_factory=ContextAction)):
    """Una conversazione nuova che parte dal riassunto di questa, con la sua etichetta e il suo modello."""
    history = _require_conversation(thread_id, req.incognito)
    summary, _ = _current_summary(thread_id, history)
    if not summary:
        raise _error(409, "no_summary", "La conversazione non ha ancora un riassunto: compattala prima.")
    new_id = f"thread_{int(time.time() * 1000)}"
    thread_store.save_summary(new_id, summary, 0, thread_store.get_summary_sensitivity(thread_id))
    title = f"{thread_store.get_thread_title(thread_id) or 'Conversazione'} (dal riepilogo)"
    thread_store.set_thread_title(new_id, title[:60])
    provider, model = thread_store.saved_thread_model(thread_id)
    if provider or model:
        thread_store.set_thread_model(new_id, provider, model)
    level = thread_store.get_thread_sensitivity(thread_id)
    if level:
        thread_store.set_thread_sensitivity(new_id, level)
    # Il riepilogo porta con sé le modalità: di un'isolata non deve uscire da qui, una pulita resta pulita
    modes = chat_modes.of_thread(thread_id)
    chat_modes.set_modes(new_id, isolated=modes.isolated or None, clean=modes.clean or None)
    return {"thread_id": new_id, "title": title[:60]}
