import logging
from typing import Optional

from langchain_core.runnables import RunnableConfig

from app.agent import mode_router as router
from app.agent.nodes.delegate import delegate_options, delegation_of
from app.agent.state import AgentState
from app.agent.stream_session import current_session_var
from app.channels.base import VOICE
from app.security import flows

logger = logging.getLogger("graph")


def _announce_mode(mode: str) -> None:
    """La modalità decisa va alla sessione del turno: la UI la mostra subito (evento `mode`) e chi si aggancia dopo la
    trova nello snapshot."""
    sess = current_session_var.get()
    if sess is not None:
        sess.set_mode(mode)


def _record_reasoning_inputs(difficulty: Optional[str], choice: Optional[str]) -> None:
    """Difficoltà e scelta dell'utente vanno alla sessione del turno: finiscono nel messaggio e le legge `inspect_image`."""
    sess = current_session_var.get()
    if sess is not None:
        sess.reasoning_used.set_inputs(difficulty, choice)


def mode_router_node(state: AgentState, config: Optional[RunnableConfig] = None) -> AgentState:
    """Classifies user task into one of 4 modes (chat, ask, act, plan) and evaluates web prefetch.

    Un task arriva con la decisione del turno che l'ha creato (`preset_route`): la riusa, senza un'altra chiamata."""
    preset = state.get("preset_route")
    if preset and preset.get("mode"):
        logger.info(f"Mode Router: decisione del turno che ha creato il task, mode='{preset['mode']}'")
        _announce_mode(preset["mode"])
        _record_reasoning_inputs(preset.get("difficulty"), state.get("reasoning_effort"))
        return {"mode": preset["mode"], "route_decision": preset, "difficulty": preset.get("difficulty")}
    task = state.get("task", "")
    force_mode = state.get("force_mode")
    model = state.get("model")
    images = state.get("images")
    has_images = bool(images and len(images) > 0)
    routing_context = state.get("routing_context")
    previous_mode = state.get("previous_mode")
    last_tool_used = state.get("last_tool_used")
    web_search_val = state.get("web_search")

    decision = router.route_turn(
        user_input=task,
        previous_mode=previous_mode,
        last_tool_used=last_tool_used,
        conversation_context=routing_context,
        force_mode=force_mode,
        model=model,
        has_images=has_images,
        web_search_override=web_search_val,
        tag=flows.join(state.get("routing_tag") or state.get("tag")),
        in_call=state.get("channel") == VOICE,
    )
    logger.info(f"Mode Router decision: mode='{decision.mode}', web_search_needed={decision.web_search_needed}, query='{decision.web_search_query}' (has_images={has_images}, prev_mode={previous_mode})")
    _announce_mode(decision.mode)
    _record_reasoning_inputs(decision.difficulty, state.get("reasoning_effort"))
    route_decision = decision.to_dict()
    delegation = delegation_of({**state, "mode": decision.mode, "route_decision": route_decision}, config)
    if delegation is not None:
        # Per le metriche e la traccia: come il messaggio ha scelto di delegare, e perché (W16)
        route_decision["delegation"] = delegation
        logger.info(f"Delegation: channel={(delegate_options(config) or {}).get('channel') or 'web'}, "
                    f"setting={delegation['setting']}, effort={delegation['effort']}, delegated={delegation['delegated']}")
    return {
        "mode": decision.mode,
        "route_decision": route_decision,
        # Sposta il livello di ragionamento di ogni fase del turno (app.agent.turn_reasoning)
        "difficulty": decision.difficulty,
    }
