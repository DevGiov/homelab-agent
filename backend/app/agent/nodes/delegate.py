"""Dopo il router: un turno act o plan in streaming diventa un task (T1_CONTRACT, punto 1).

Chi avvia il turno dice se può delegare mettendo gli argomenti del turno in `config["configurable"]["delegate"]`: solo
il turno in streaming della Web UI o di un canale (`agent_runner.start_turn`), con `tasks.enabled` acceso. Il config
non resta nello stato salvato dal checkpointer, quindi un turno sincrono sullo stesso thread non eredita il permesso.

Il turno che delega crea il task e va dritto a `respond` con la risposta fissa, senza altre chiamate al modello: niente
memoria, ricerca web né sottografo. La conversazione è subito libera; il task parte quando il turno ha salvato la
risposta (agent_runner).
"""
from typing import Any, Dict, Optional

from langchain_core.runnables import RunnableConfig

from app.agent.nodes.act import executes_shown_plan
from app.agent.state import AgentState
from app.security import flows

DELEGATE = "delegate"
CONTINUE = "retrieve_memory"
DELEGATED_MODES = ("act", "plan")
FIXED_REPLY = "Ci penso io: ti scrivo qui quando ho finito."


def delegate_options(config: Optional[RunnableConfig]) -> Optional[Dict[str, Any]]:
    return ((config or {}).get("configurable") or {}).get("delegate")


def delegate_choice(state: AgentState, config: RunnableConfig) -> str:
    if delegate_options(config) is None or state.get("mode") not in DELEGATED_MODES or executes_shown_plan(state):
        return CONTINUE
    return DELEGATE


def delegate_node(state: AgentState, config: RunnableConfig) -> AgentState:
    from app.tasks import manager

    # La decisione del router (modalità e ricerca web) la riusa il task, senza chiamarlo di nuovo
    options = {**(delegate_options(config) or {}), "route_decision": state.get("route_decision")}
    task = manager.create_task(thread_id=state["thread_id"], request=state.get("task", ""), mode=state["mode"],
                               options=options, tag=state.get("tag"))
    return {
        "mode": "task",
        "delegated_task": {"task_id": task["task_id"], "status": task["status"], "request": task["request"]},
        "final_response": FIXED_REPLY,
        # Il testo è fisso: non porta i dati della conversazione (un canale lo consegna senza conferma)
        "tag": flows.PUBLIC_TAG.to_dict(),
        # Lo stato del turno precedente resta salvato: questa risposta non ha traccia, piano, ragionamento né approvazione
        "plan": {},
        "execution_trace": None,
        "rollback_trace": None,
        "reasoning_content": None,
        "web_prefetch_data": None,
        "web_prefetch_metadata": None,
        "memory_withheld": None,
        "approval_required": None,
        "request_id": None,
        "approval_prompt": None,
        "command_preview": None,
        "command_prefix": None,
        "risk_reason": None,
        "expires_at": None,
        "auto_review": None,
    }
