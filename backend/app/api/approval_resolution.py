"""La risoluzione di una richiesta di approvazione, la stessa per la Web UI (`POST /v1/approvals/{id}/resolve`) e per i
canali (i pulsanti di C2, con `resolved_by = "<canale>:<id utente>"`): una run di automazione riprende la run, un task
riprende il task, un turno sospeso riprende in streaming sul suo thread; senza il turno salvato, il tool approvato si
esegue qui e la risposta è una sintesi del risultato."""
import json
import logging
import threading
from datetime import datetime
from typing import Any, Dict, Optional

from fastapi import HTTPException

from app.agent.identity import opening
from app.agent.llm_calls import call_llm
from app.agent.turn_reasoning import TurnReasoning
from app.agent.turn_resume import meta_of
from app.api.deps import refuse_incognito
from app.api.schemas import ResolveApprovalRequest
from app.core.text_utils import clean_synthesis_content
from app.llm import roles
from app.memory import thread_store
from app.security import flows

logger = logging.getLogger("api")


def closed_error(request_id: str) -> HTTPException:
    """404 id sconosciuto, 409 già risolta (con l'azione registrata), 410 scaduta: la scheda lo dice e si chiude."""
    from app.security import approvals
    detail = approvals.closed_approval(request_id)
    return HTTPException(status_code=approvals.CLOSED_HTTP_STATUS[detail["code"]], detail=detail)


def _resolve_for_run(request_id: str, action: str, resolved_by: str) -> Optional[Dict[str, Any]]:
    """Una richiesta che appartiene a una run di automazione la riprende; None se non è di una run."""
    from app.automations.db import approvals as approvals_db
    from app.automations.db import runs as runs_db
    from app.automations.routes.common import get_runner
    from app.security import approvals

    pending = approvals_db.get_automation_approval(request_id)
    if not pending or not runs_db.get_run(pending["run_id"]):
        return None
    # Una richiesta già decisa o scaduta non riprende la run: la risposta dice quale dei due
    if pending.get("status") != "pending" or approvals.expire_if_overdue(pending):
        raise closed_error(request_id)
    threading.Thread(target=get_runner().resume_run, args=(pending["run_id"], request_id, action, resolved_by), daemon=True).start()
    return {"request_id": request_id, "status": "denied" if action in ("deny", "false", "refuse") else "approved", "action": action,
            "tool_name": pending["tool_name"], "arguments": pending["arguments"], "run_id": pending["run_id"]}


def resolve_request(request_id: str, action: str, resolved_by: str = "user") -> Dict[str, Any]:
    """La risoluzione di una richiesta, la stessa per la Web UI e per i canali (`resolved_by` = "telegram:<id>"): una run
    di automazione riprende la run, un task riprende il task, un turno sospeso riprende in streaming sul suo thread
    (`resumed`, `thread_id`). Una richiesta chiusa solleva l'HTTPException di `closed_error`; una che si approva solo da uno
    schermo, 403 `needs_screen`."""
    from app.agent import turn_checkpoints
    from app.api.agent_runner import start_turn_resume, thread_has_active_turn
    from app.registry.manager import get_registry_manager
    from app.security import approvals

    action = action.lower().strip()
    denied = action in ("deny", "false", "refuse")
    req_body = ResolveApprovalRequest(action=action, resolved_by=resolved_by)

    if approvals.needs_screen(request_id, action, req_body.resolved_by):
        raise HTTPException(status_code=403, detail=approvals.NEEDS_SCREEN)

    resumed_run = _resolve_for_run(request_id, action, req_body.resolved_by)
    if resumed_run is not None:
        return resumed_run

    checkpoint = turn_checkpoints.load(request_id)
    pending = approvals.get_approval_request(request_id)
    if checkpoint is None and pending is not None:
        refuse_incognito(pending.thread_id)  # senza il turno salvato, esito e risposta finirebbero su disco
    # Un'approvazione chiesta da un task riprende il task, non un turno della conversazione (T1_CONTRACT, punto 6)
    task_id = meta_of(checkpoint).get("task_id") if checkpoint else None
    if task_id:
        from app.tasks.manager import get_manager
        if not get_manager().waiting_on(task_id):
            raise HTTPException(status_code=409, detail={"code": "task_not_waiting"})
    elif checkpoint and thread_has_active_turn(meta_of(checkpoint)["thread_id"]):
        raise HTTPException(status_code=409, detail="La chat ha un altro turno in corso: fermalo o aspetta che finisca.")

    req = approvals.resolve_approval(request_id, action=action, resolved_by=req_body.resolved_by)
    if req is None or req.status == "expired":
        error = closed_error(request_id)
        if error.status_code == 410:
            # Il turno sospeso su una richiesta scaduta non riprenderà più; il task che la aspettava finisce qui
            turn_checkpoints.delete(request_id)
            if task_id:
                from app.tasks.manager import get_manager
                get_manager().fail_waiting(task_id)
        raise error

    if task_id:
        from app.tasks.manager import TaskCommandError, get_manager
        try:
            task = get_manager().resume_from_approval(checkpoint, request_id, not denied)
        except TaskCommandError as e:
            raise HTTPException(status_code=409, detail={"code": e.code}) from e
        return {
            "request_id": request_id,
            "status": "denied" if denied else "approved",
            "action": action,
            "tool_name": req.tool_name,
            "arguments": req.arguments,
            "resumed": True,
            "thread_id": task["thread_id"],
            "task_id": task_id,
        }

    # Il turno che ha chiesto l'approvazione riprende da dove si era fermato, in streaming
    if checkpoint:
        thread_id = start_turn_resume(checkpoint, request_id, not denied)
        return {
            "request_id": request_id,
            "status": "denied" if denied else "approved",
            "action": action,
            "tool_name": req.tool_name,
            "arguments": req.arguments,
            "resumed": True,
            "thread_id": thread_id,
        }

    if denied:
        if req.thread_id:
            thread_store.save_assistant_message(req.thread_id, {
                "response": f"🛑 **Azione annullata**: L'esecuzione del tool `{req.tool_name}` è stata rifiutata dall'utente.",
                "tool_used": req.tool_name,
                "error": True
            })
        return {
            "request_id": request_id,
            "status": "denied",
            "tool_name": req.tool_name,
            "message": f"Azione per il tool '{req.tool_name}' rifiutata."
        }

    # Esecuzione del tool autorizzato
    result = get_registry_manager().execute_approved_tool(request_id)

    # L'esecuzione ha fatto emergere un'ulteriore approvazione (es. sandbox codice non disponibile):
    # nessuna sintesi, la nuova richiesta viene mostrata come card inline
    if isinstance(result, dict) and result.get("approval_required"):
        trace = [{
            "step_id": 1,
            "tool_name": req.tool_name,
            "args": req.arguments,
            "result": result,
            "reasoning": f"Tool autorizzato dall'utente ({action}): richiesta un'ulteriore autorizzazione",
            "approval_required": True,
            "request_id": result.get("request_id"),
            "approval_prompt": result.get("message"),
            "command_preview": result.get("command_preview"),
            "command_prefix": result.get("command_prefix"),
            "risk_reason": result.get("risk_reason"),
            "expires_at": result.get("expires_at"),
        }]
        if req.thread_id:
            thread_store.save_assistant_message(req.thread_id, {
                "response": result.get("message", ""),
                "tool_used": req.tool_name,
                "execution_trace": trace,
                "mode": req.mode or "act",
                "error": False,
            })
        return {
            "request_id": request_id,
            "status": "approved",
            "action": action,
            "tool_name": req.tool_name,
            "arguments": req.arguments,
            "result": result,
            "response": result.get("message", ""),
            "execution_trace": trace,
        }

    # Recupera task utente associato alla richiesta
    user_task = getattr(req, "task", None)
    if not user_task and req.thread_id:
        try:
            msgs = thread_store.get_thread_messages(req.thread_id)
            user_msgs = [m for m in msgs if m.get("sender") == "user"]
            if user_msgs:
                user_task = user_msgs[-1].get("content") or user_msgs[-1].get("text") or ""
        except Exception as e:
            logger.warning(f"Impossibile recuperare ultimo messaggio utente: {e}")

    # Sintesi LLM del risultato
    from app.registry.search_security import UNTRUSTED_CONTEXT_POLICY
    res_str = json.dumps(result, ensure_ascii=False) if isinstance(result, (dict, list)) else str(result)
    obs_text = f"Tool '{req.tool_name}' con argomenti {json.dumps(req.arguments, ensure_ascii=False)} -> {res_str}"
    if len(obs_text) > 4000:
        obs_text = obs_text[:4000] + "\n... [output troncato per brevità]"

    summary_system_prompt = (
        f"Current System Date and Time: {datetime.now().strftime('%A %d %B %Y, %H:%M:%S')}\n"
        f"{opening()}"
        "You are writing the outcome of an action the user approved.\n"
        f"{UNTRUSTED_CONTEXT_POLICY}"
    )
    summary_prompt = (
        f"User's original request: '{user_task or 'Execute the requested command'}'\n\n"
        f"Authorized and executed action result:\n{obs_text}\n\n"
        f"Provide a comprehensive, conversational, and detailed final response. "
        f"Interpret the tool output, directly address the user's request, "
        f"and clearly explain the outcome (highlight any errors such as missing files, missing configurations, or non-existent containers). "
        f"Respond in natural prose (never provide raw JSON as your only response): this is the direct answer for the user."
    )

    synthesized_text = ""
    # La sintesi legge la conversazione (la richiesta) e il risultato del tool: la risposta salvata ne prende
    # l'etichetta; se non si riesce a calcolarla resta privata
    syn_tag = flows.tag_of(flows.Label.PRIVATE, "conversazione")
    try:
        syn_tag = flows.join(flows.tag_of(thread_store.thread_label(req.thread_id) or "public", "conversazione")
                             if req.thread_id else None, flows.result_tag(req.tool_name, req.arguments, result))
        # Al livello di una risposta (docs/reasoning/REASONING_EFFORT_DESIGN.md, 3.2). Senza un turno salvato, difficoltà e scelta non si sanno
        syn_res = call_llm(
            summary_prompt,
            system_prompt=summary_system_prompt,
            max_tokens=4096,
            thinking=TurnReasoning.from_dict({"mode": req.mode or "act"}).answer(),
            stream_mode="none",
            tag=syn_tag,
            role=roles.ANSWER,
        )
        raw_ans = syn_res.get("content", "") if syn_res else ""
        synthesized_text = clean_synthesis_content(raw_ans)
    except Exception as e:
        logger.warning(f"Errore durante la sintesi LLM post-approvazione: {e}")

    if not synthesized_text:
        res_preview = res_str[:1500] + ("\n... [troncato]" if len(res_str) > 1500 else "")
        synthesized_text = f"Tool `{req.tool_name}` approvato ed eseguito con successo.\n\n```json\n{res_preview}\n```"

    trace = [
        {
            "step_id": 1,
            "tool_name": req.tool_name,
            "args": req.arguments,
            "result": result,
            "reasoning": f"Tool autorizzato dall'utente ({action})"
        }
    ]

    if req.thread_id:
        thread_store.save_assistant_message(req.thread_id, {
            "response": synthesized_text,
            "tool_used": req.tool_name,
            "execution_trace": trace,
            "mode": req.mode or "act",
            "error": isinstance(result, dict) and bool(result.get("error")),
            "sensitivity": syn_tag.to_dict(),
        })

    return {
        "request_id": request_id,
        "status": "approved",
        "action": action,
        "tool_name": req.tool_name,
        "arguments": req.arguments,
        "result": result,
        "response": synthesized_text,
        "execution_trace": trace,
        "sensitivity": syn_tag.to_dict(),
    }
