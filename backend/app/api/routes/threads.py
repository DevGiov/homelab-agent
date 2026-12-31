"""Thread di conversazione: elenco, dettaglio, titoli, versioni dei messaggi, cancellazione."""
import logging
import sqlite3
import time
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel

from app.agent.stream_session import (
    get_session,
)
from app.api import agent_runner
from app.api.deps import refuse_incognito, verify_api_key
from app.api.schemas import (
    SaveVersionsDataRequest,
    SetThreadTitleRequest,
    SwitchVersionRequest,
    ThreadSummary,
)
from app.channels import call_audio
from app.core.config import settings
from app.memory import chat_modes, forget, thread_store
from app.notes import store as notes_store
from app.review import store as review_store
from app.security import approvals
from app.security.approval_question import question
from app.tasks import store as task_store
from app.tasks.manager import KEY_PREFIX as TASK_KEY_PREFIX
from app.tasks.manager import is_task_key

logger = logging.getLogger("api")

router = APIRouter(tags=["threads"])
# Le route che scrivono qualcosa di una conversazione
_SAVES = [Depends(verify_api_key), Depends(refuse_incognito)]

# Anteprima dell'ultimo messaggio nell'elenco: la lista non deve portare i messaggi interi (ISS-52)
LAST_MESSAGE_PREVIEW_CHARS = 200


def last_message_preview(text: Optional[str]) -> Optional[str]:
    """Al massimo `LAST_MESSAGE_PREVIEW_CHARS` caratteri, con gli spazi (a capo compresi) compressi in uno."""
    if text is None:
        return None
    return " ".join(text.split())[:LAST_MESSAGE_PREVIEW_CHARS]


@router.get("/v1/threads", response_model=List[ThreadSummary], dependencies=[Depends(verify_api_key)])
async def list_threads():
    try:
        conn = sqlite3.connect(settings.checkpoint_db_path)
        cursor = conn.cursor()
        # Lo store dei messaggi è la fonte di verità: i thread con soli checkpoint (incognito, CLI) non compaiono
        cursor.execute("""
            SELECT m.thread_id, COALESCE(c.cp_count, 0)
            FROM (
                SELECT thread_id, MAX(rowid) AS last_activity FROM thread_messages
                WHERE thread_id IS NOT NULL AND thread_id != '' GROUP BY thread_id
            ) m
            LEFT JOIN (SELECT thread_id, COUNT(*) AS cp_count FROM checkpoints GROUP BY thread_id) c USING (thread_id)
            ORDER BY m.last_activity DESC
        """)
        rows = cursor.fetchall()

        cursor.execute("SELECT thread_id, title FROM thread_metadata")
        titles_map = dict(cursor.fetchall())
        conn.close()

        summaries = []
        found_tids = set()
        for row in rows:
            tid, count = row
            found_tids.add(tid)
            last_msg = thread_store.get_last_message(tid)

            sess = get_session(tid)
            is_active = sess is not None and sess.is_active()
            modes = chat_modes.of_thread(tid)

            summaries.append(ThreadSummary(
                thread_id=tid,
                title=titles_map.get(tid),
                last_message=last_message_preview(last_msg),
                checkpoint_count=count,
                is_active=is_active,
                queued=agent_runner.queued_count(tid),
                isolated=modes.isolated,
                clean=modes.clean,
            ))

        # Aggiungi eventuali sessioni attive non ancora persistite in SQLite
        from app.agent.stream_session import _active_sessions, _sessions_lock
        with _sessions_lock:
            active_items = [(tid, s) for tid, s in _active_sessions.items() if s.is_active()]
        for atid, asess in active_items:
            # La sessione di un task (`task:<id>`) non è una conversazione: il task sta in quella di partenza. Una
            # conversazione in incognito non si elenca
            if atid not in found_tids and not is_task_key(atid) and not asess.incognito:
                modes = chat_modes.of_thread(atid)
                summaries.insert(0, ThreadSummary(
                    thread_id=atid,
                    title=titles_map.get(atid),
                    last_message=last_message_preview(asess.task),
                    checkpoint_count=0,
                    is_active=True,
                    queued=agent_runner.queued_count(atid),
                    isolated=modes.isolated,
                    clean=modes.clean,
                ))

        return summaries
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to list threads: {str(e)}") from e


def _thread_task_summaries(thread_id: str, messages: list) -> list:
    """I `TaskSummary` dei task recenti o attivi della conversazione e di quelli a cui appartiene un suo messaggio (la
    scheda di presa in carico, un'approvazione, il risultato)."""
    tasks = {t["task_id"]: t for t in task_store.thread_tasks(thread_id)}
    for message in messages:
        task_id = message.get("task_id") or (message.get("task") or {}).get("task_id")
        if task_id and task_id not in tasks and message.get("sender") == "assistant":
            task = task_store.get(task_id)
            if task is not None and task["thread_id"] == thread_id:
                tasks[task_id] = task
    return [task_store.summary(t) for t in tasks.values()]


def _with_approval_state(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Accanto a ogni richiesta di approvazione, com'è adesso: lo sa il server, non la posizione del messaggio."""
    for message in messages:
        step = thread_store.request_step(message.get("execution_trace")) if message.get("sender") == "assistant" else None
        if step is not None:
            message["approval_state"] = {**approvals.state_of(step["request_id"]), "question": step.get("question") or question(
                step.get("tool_name") or "", step.get("args"), step.get("command_preview"))}
    return messages


@router.get("/v1/threads/{thread_id}", dependencies=[Depends(verify_api_key)])
async def get_thread(thread_id: str):
    try:
        conn = sqlite3.connect(settings.checkpoint_db_path)
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) FROM checkpoints WHERE thread_id = ?", (thread_id,))
        count = cursor.fetchone()[0]
        conn.close()

        # Turno e coda letti insieme, prima dei messaggi (agent_runner.thread_state)
        sess, queued = agent_runner.thread_state(thread_id)
        stored_messages = _with_approval_state(thread_store.get_thread_messages(thread_id))

        # Sessione attiva: lo stato in tempo reale non è ancora nello store
        is_active = sess is not None and sess.is_active()
        is_paused = sess.is_paused() if sess else False
        active_snapshot = sess.get_snapshot() if is_active else None

        # Di una conversazione in incognito non si restituiscono i messaggi, nemmeno quelli in corso: il client li ha già, e
        # si riaggancia allo stream
        if is_active and sess.incognito:
            active_snapshot = None
        elif is_active:
            if not stored_messages and sess.task:
                stored_messages.append({
                    "id": f"user_live_{thread_id}",
                    "sender": "user",
                    "content": sess.task,
                    "timestamp": time.strftime("%H:%M")
                })
            last_msg = stored_messages[-1] if stored_messages else None
            if not last_msg or last_msg.get("sender") == "user":
                stored_messages.append({
                    "id": f"ast_live_{thread_id}",
                    "sender": "assistant",
                    "content": sess.partial_content or "",
                    "reasoning_content": sess.reasoning_content or "",
                    # None finché il router non ha deciso: il client non deve inventare una modalità
                    "mode": sess.mode,
                    "tool_used": sess.active_tool,
                    "plan_steps": sess.plan_steps,
                    "plan_structure": sess.plan_structure,
                    "execution_trace": sess.execution_trace,
                    "metrics": sess.get_metrics(),
                    "isRunning": True,
                    "timestamp": time.strftime("%H:%M")
                })

        provider, model = thread_store.get_thread_model(thread_id)
        modes = chat_modes.of_thread(thread_id)
        return {
            "thread_id": thread_id,
            "title": thread_store.get_thread_title(thread_id),
            # La scelta della conversazione (docs/providers/PROVIDERS_DESIGN.md, 5.8.1): il provider (predefinito per
            # le conversazioni di prima) e il modello (None = il predefinito del provider)
            "provider": provider,
            "model": model,
            # Livello minimo della conversazione scelto dall'utente (app.security.flows); None = public
            "sensitivity_level": thread_store.get_thread_sensitivity(thread_id),
            "isolated": modes.isolated,
            "clean": modes.clean,
            "checkpoint_count": count,
            "messages": stored_messages,
            "is_active": is_active,
            "is_paused": is_paused,
            "active_snapshot": active_snapshot,
            # Messaggi mandati a turno in corso: partono in quest'ordine, non sono ancora nella conversazione
            "queued": queued,
            # Task nati da questa conversazione: quelli non finiti e quelli finiti nell'ultima ora, più quelli i cui messaggi
            # stanno nella cronologia, che la chat mostra come un blocco solo (TaskSummary, W18)
            "tasks": _thread_task_summaries(thread_id, stored_messages),
        }

    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to get thread details: {str(e)}") from e


@router.delete("/v1/threads/{thread_id}/queue/{queue_id}", status_code=204, dependencies=[Depends(verify_api_key)])
async def remove_queued_message(thread_id: str, queue_id: str):
    """Toglie un messaggio dalla coda del thread. 404 `not_queued` se non c'è più (già partito o già tolto)."""
    if not agent_runner.remove_queued(thread_id, queue_id):
        raise HTTPException(status_code=404, detail={"code": "not_queued"})
    return Response(status_code=204)


@router.patch("/v1/threads/{thread_id}/title", dependencies=_SAVES)
async def update_thread_title(thread_id: str, req: SetThreadTitleRequest):
    thread_store.set_thread_title(thread_id, req.title)
    return {"status": "ok", "thread_id": thread_id, "title": req.title}


@router.post("/v1/threads/{thread_id}/title/generate", dependencies=_SAVES)
def force_generate_thread_title(thread_id: str, model: Optional[str] = None, provider: Optional[str] = None):
    """Rigenera il titolo con il provider e il modello indicati, altrimenti con quelli della conversazione."""
    last_msg = thread_store.get_last_message(thread_id) or "Nuova chat"
    from app.llm import providers
    saved_provider, saved_model = thread_store.get_thread_model(thread_id)
    try:
        chosen = providers.require_provider(provider or saved_provider)
    except providers.ProviderUnavailableError as e:
        raise HTTPException(status_code=409, detail={"code": "provider_disabled", "message": str(e)}) from e
    title = thread_store.generate_and_save_title(thread_id, last_msg, model=model or saved_model, provider=chosen)
    return {"status": "ok", "thread_id": thread_id, "title": title}


@router.post("/v1/threads/{thread_id}/messages/{message_id}/version", dependencies=_SAVES)
async def switch_message_version(thread_id: str, message_id: str, req: SwitchVersionRequest):
    thread_store.update_message_version(thread_id, message_id, req.version_index)
    return {"status": "ok", "thread_id": thread_id, "message_id": message_id, "version_index": req.version_index}


@router.post("/v1/threads/{thread_id}/messages/{message_id}/versions_data", dependencies=_SAVES)
async def update_message_versions(thread_id: str, message_id: str, req: SaveVersionsDataRequest):
    thread_store.update_message_versions_data(thread_id, message_id, req.versions, req.version_index)
    return {"status": "ok", "thread_id": thread_id, "message_id": message_id}


def _cancel_tasks(thread_id: Optional[str]) -> None:
    """I task ancora attivi di una conversazione eliminata (o di tutte) si annullano: il risultato non avrebbe dove andare."""
    from app.tasks import store as task_store
    from app.tasks.manager import get_manager
    for task in task_store.list_tasks("active", thread_id):
        try:
            get_manager().cancel(task["task_id"])
        except Exception as e:
            logger.warning(f"Task '{task['task_id']}' non annullato con la conversazione: {e}")


def _keep_isolated(thread_ids) -> None:
    """Di una conversazione isolata eliminata resta il segno: i suoi task finiti restano in elenco, e senza diventerebbero
    leggibili dalle altre conversazioni."""
    for thread_id in thread_ids:
        chat_modes.set_modes(thread_id, isolated=True)


def _delete_checkpoints(cursor: sqlite3.Cursor, thread_ids: List[str]) -> int:
    """Checkpoint e scritture in sospeso (`writes`) di LangGraph per quei thread; quanti checkpoint ha tolto. Senza le
    scritture, ogni conversazione eliminata lascerebbe nel database i risultati intermedi dei suoi passi."""
    deleted = 0
    for tid in thread_ids:
        cursor.execute("DELETE FROM checkpoints WHERE thread_id = ?", (tid,))
        deleted += cursor.rowcount
        cursor.execute("DELETE FROM writes WHERE thread_id = ?", (tid,))
    return deleted


@router.delete("/v1/threads/{thread_id}", dependencies=[Depends(verify_api_key)])
async def delete_single_thread(thread_id: str):
    with agent_runner.deleting(thread_id):
        _cancel_tasks(thread_id)
        # Anche i thread dei suoi task (`task:<id>`): la loro storia non ha più una conversazione a cui tornare
        task_threads = [f"{TASK_KEY_PREFIX}{t['task_id']}" for t in task_store.list_tasks("all", thread_id)]
        try:
            # Prima di tutto: se l'audio non si cancella la conversazione resta, e si può riprovare
            call_audio.delete_thread(thread_id)
            approvals.close_for_deleted([thread_id, *task_threads])
            conn = sqlite3.connect(settings.checkpoint_db_path)
            cursor = conn.cursor()
            deleted_rows = _delete_checkpoints(cursor, [thread_id])
            _delete_checkpoints(cursor, task_threads)
            isolated = chat_modes.of_thread(thread_id).isolated
            cursor.execute("DELETE FROM thread_metadata WHERE thread_id = ?", (thread_id,))
            conn.commit()
            conn.close()
            if isolated:
                _keep_isolated([thread_id])
            notes_store.detach_thread(thread_id, isolated=isolated)

            thread_store.delete_thread_messages(thread_id)
            review_store.forget(thread_id)

            return {"status": "deleted", "thread_id": thread_id, "deleted_checkpoints": deleted_rows}
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Failed to delete thread '{thread_id}': {str(e)}") from e

@router.delete("/v1/threads", dependencies=[Depends(verify_api_key)])
async def delete_all_threads():
    with agent_runner.deleting():
        _cancel_tasks(None)
        try:
            call_audio.wipe()
            approvals.close_for_deleted()
            conn = sqlite3.connect(settings.checkpoint_db_path)
            cursor = conn.cursor()
            cursor.execute("DELETE FROM checkpoints")
            deleted_rows = cursor.rowcount
            cursor.execute("DELETE FROM writes")
            isolated = chat_modes.isolated_threads()
            cursor.execute("DELETE FROM thread_metadata")
            conn.commit()
            conn.close()
            _keep_isolated(isolated)
            notes_store.detach_all(isolated)

            thread_store.clear_all_thread_messages()
            review_store.forget()

            return {"status": "cleared", "deleted_checkpoints": deleted_rows}
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Failed to clear threads: {str(e)}") from e


class SensitivityLevelRequest(BaseModel):
    level: Literal["public", "internal", "private"]


@router.put("/v1/threads/{thread_id}/sensitivity", dependencies=_SAVES)
async def set_thread_sensitivity(thread_id: str, req: SensitivityLevelRequest):
    """Livello minimo della conversazione: vale per i messaggi successivi. Abbassarlo è una scelta dell'utente che la UI
    conferma prima di chiamare: resta nell'audit."""
    from app.security import audit_log

    previous = thread_store.get_thread_sensitivity(thread_id) or "public"
    thread_store.set_thread_sensitivity(thread_id, req.level)
    audit_log.log_label_lowered("thread", previous, req.level, thread_id=thread_id)
    return {"thread_id": thread_id, "sensitivity_level": req.level, "previous": previous}


class ModesRequest(BaseModel):
    isolated: Optional[bool] = None
    clean: Optional[bool] = None
    forget: bool = False  # conta solo insieme a `isolated: true`


def _modes_view(thread_id: str) -> dict:
    modes = chat_modes.of_thread(thread_id)
    return {"isolated": modes.isolated, "clean": modes.clean, "remembered": forget.remembered(thread_id)}


@router.get("/v1/threads/{thread_id}/modes", dependencies=[Depends(verify_api_key)])
def get_thread_modes(thread_id: str):
    """Le modalità della conversazione e quanti elementi la memoria ha preso solo da lei."""
    return _modes_view(thread_id)


@router.patch("/v1/threads/{thread_id}/modes", dependencies=_SAVES)
def set_thread_modes(thread_id: str, req: ModesRequest):
    """Cambia le modalità (docs/memory/CHAT_MODES_DESIGN.md, 2). Isolando con `forget` la memoria dimentica ciò che viene
    solo da qui."""
    if not thread_store.conversation_exists(thread_id):
        raise HTTPException(status_code=404, detail={"code": "no_conversation"})
    # Prima la modalità: da qui in poi niente di nuovo entra in memoria, poi si toglie ciò che c'è
    chat_modes.set_modes(thread_id, isolated=req.isolated, clean=req.clean)
    forgotten = forget.forget(thread_id) if req.forget and req.isolated else 0
    return {**_modes_view(thread_id), "forgotten": forgotten}


@router.delete("/v1/incognito/{thread_id}", status_code=204, dependencies=[Depends(verify_api_key)])
def delete_incognito(thread_id: str):
    """La conversazione in incognito si cancella subito; 204 anche se non c'era."""
    agent_runner.discard_incognito(thread_id)
    return Response(status_code=204)
