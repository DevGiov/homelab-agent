"""Ripresa di un turno di chat sospeso su un'approvazione: il loop o il piano ripartono dallo stato salvato."""
from typing import Any, Dict

from app.agent.state import AgentState
from app.agent.stream_session import current_session_var
from app.agent.turn_reasoning import TurnReasoning
from app.devices import origin
from app.security import flows, provider_grant
from app.ui import surfaces


def clean_sources(state: AgentState) -> Dict[str, Any]:
    """Ciò che può leggere la chiamata che riscrive un'uscita di dati senza la memoria (AgentLoop._clean_call): la sola
    richiesta e gli ultimi messaggi che vede il router, ognuno con il suo tag."""
    return {
        "request_tag": state.get("request_tag"),
        "recent_turns": state.get("routing_context"),
        "recent_tag": state.get("routing_tag"),
    }


def tool_scope(state: AgentState) -> Dict[str, Any]:
    """I tool del turno scelti dal router (`tool_groups`, None = tutti) e quelli dei passi recenti del thread, per
    `run_agent_loop` (app.agent.tool_groups)."""
    return {
        "tool_groups": (state.get("route_decision") or {}).get("tool_groups"),
        "recent_tools": state.get("recent_tools") or [],
    }


def turn_meta(state: AgentState) -> Dict[str, Any]:
    """Quello che serve per riprendere il turno, oltre allo stato del loop o del piano."""
    return {
        "thread_id": state.get("thread_id"),
        # Un task: la conversazione di partenza e l'id, così l'approvazione riprende il task e non un turno
        "context_thread_id": state.get("context_thread_id"),
        "task_id": state.get("task_id"),
        "task": state.get("task", ""),
        "mode": state.get("mode"),
        "provider": state.get("provider"),
        "model": state.get("model"),
        # Scelta dell'utente e difficoltà del router: il livello di ragionamento delle fasi, anche dopo una ripresa
        "reasoning": TurnReasoning.from_state(state).to_dict(),
        "incognito": bool(state.get("incognito")),
        # Il consenso vale per la risposta, anche se in mezzo c'è un'approvazione (app.security.provider_grant)
        "provider_grant": provider_grant.reasons(),
        "security_mode": state.get("security_mode") or "auto",
        # La richiesta è un messaggio inoltrato da un canale: testo di terzi, anche per un piano che riparte
        "request_forwarded": flows.is_forwarded(state.get("request_tag")),
        "request_choice": state.get("request_choice"),  # la richiesta è il testo di un pulsante: anche dopo una ripresa
        "device": state.get("device"),  # chiesta a un dispositivo: vale anche dopo una ripresa
        "channel": state.get("channel"),
    }


def meta_of(checkpoint: Dict[str, Any]) -> Dict[str, Any]:
    state = checkpoint["state"]
    return state["meta"] if checkpoint["kind"] == "plan" else state["constructor"]["meta"]


def resume_checkpoint(checkpoint: Dict[str, Any], request_id: str, approved: bool) -> Dict[str, Any]:
    """Esegue il seguito del turno e ne restituisce il risultato, nella forma degli stati del grafo."""
    from app.agent import llm_calls
    from app.agent.agent_loop import AgentLoop
    from app.agent.execution_log import resume_plan

    state = checkpoint["state"]
    origin.device_var.set(meta_of(checkpoint).get("device"))
    origin.channel_var.set(meta_of(checkpoint).get("channel"))
    surfaces.surface_var.set(surfaces.surface_of(meta_of(checkpoint).get("channel"), meta_of(checkpoint).get("device")))
    sess = current_session_var.get()
    if sess is not None:
        sess.reasoning_used.restore(meta_of(checkpoint).get("reasoning"), state.get("reasoning_used"))
    if checkpoint["kind"] == "plan":
        return resume_plan(state, request_id, approved)
    meta = state["constructor"]["meta"]
    fns = llm_calls.agent_loop_llm_fns(meta.get("model"), state["constructor"]["images"])
    return AgentLoop.restore(state, fns["call_llm_fn"], fns["call_llm_structured_fn"], fns.get("call_llm_native_fn")).resume(request_id, approved)
