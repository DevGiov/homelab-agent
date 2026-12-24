"""Grafo LangGraph dell'agente: intake → ultimi messaggi → routing → memoria della modalità → prefetch web → sottografo → risposta.

Dopo il routing un turno act o plan che può delegare (agent.nodes.delegate) crea un task e va dritto alla risposta.
Dopo uno stop dell'utente ogni passaggio porta direttamente alla risposta, che tiene ciò che è già stato prodotto."""
import sqlite3
from functools import lru_cache
from typing import Callable, List

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, StateGraph

from app.agent.nodes.act import act_graph_node
from app.agent.nodes.ask import ask_graph_node
from app.agent.nodes.chat import chat_graph_node
from app.agent.nodes.delegate import CONTINUE, DELEGATE, delegate_choice, delegate_node
from app.agent.nodes.intake import intake_node
from app.agent.nodes.plan import plan_graph_node
from app.agent.nodes.respond import respond_node
from app.agent.nodes.retrieve_memory import recent_turns_node, retrieve_memory_node
from app.agent.nodes.routing import mode_router_node
from app.agent.nodes.web_prefetch import web_prefetch_node
from app.agent.state import AgentState
from app.agent.stream_session import turn_stopped
from app.core.config import settings


@lru_cache(maxsize=1)
def get_checkpointer() -> SqliteSaver:
    """Checkpointer condiviso; lo schema (checkpoints/writes) lo crea app.startup.init_storage."""
    return SqliteSaver(sqlite3.connect(settings.checkpoint_db_path, check_same_thread=False))


def route_to_subgraph(state: AgentState) -> str:
    """Conditional edge decision based on mode."""
    mode = state.get("mode", "plan")
    if mode in ["chat", "ask", "act", "plan"]:
        return f"{mode}_graph"
    return "plan_graph"


def _unless_stopped(workflow: StateGraph, source: str, choose: Callable[[AgentState, RunnableConfig], str],
                    targets: List[str]) -> None:
    """L'arco da `source`: quello che dice `choose`, ma a turno fermato si va alla risposta."""
    def route(state: AgentState, config: RunnableConfig) -> str:
        return "respond" if turn_stopped() else choose(state, config)

    workflow.add_conditional_edges(source, route, list(dict.fromkeys([*targets, "respond"])))


def build_graph(persistent: bool = True):
    """`persistent` False: lo stato del turno non si scrive su disco, nemmeno mentre lavora (turni in incognito)."""
    workflow = StateGraph(AgentState)

    workflow.add_node("intake", intake_node)
    workflow.add_node("recent_turns", recent_turns_node)
    workflow.add_node("retrieve_memory", retrieve_memory_node)
    workflow.add_node("web_prefetch", web_prefetch_node)
    workflow.add_node("mode_router_node", mode_router_node)
    workflow.add_node(DELEGATE, delegate_node)

    # Subgraph nodes
    workflow.add_node("chat_graph", chat_graph_node)
    workflow.add_node("ask_graph", ask_graph_node)
    workflow.add_node("act_graph", act_graph_node)
    workflow.add_node("plan_graph", plan_graph_node)

    workflow.add_node("respond", respond_node)

    workflow.set_entry_point("intake")
    _unless_stopped(workflow, "intake", lambda state, config: "recent_turns", ["recent_turns"])
    _unless_stopped(workflow, "recent_turns", lambda state, config: "mode_router_node", ["mode_router_node"])
    # `CONTINUE` è il nome del nodo che segue il router quando il turno non diventa un task
    _unless_stopped(workflow, "mode_router_node", delegate_choice, [DELEGATE, CONTINUE])
    workflow.add_edge(DELEGATE, "respond")
    _unless_stopped(workflow, "retrieve_memory", lambda state, config: "web_prefetch", ["web_prefetch"])
    _unless_stopped(workflow, "web_prefetch", lambda state, config: route_to_subgraph(state),
                    ["chat_graph", "ask_graph", "act_graph", "plan_graph"])

    workflow.add_edge("chat_graph", "respond")
    workflow.add_edge("ask_graph", "respond")
    workflow.add_edge("act_graph", "respond")
    workflow.add_edge("plan_graph", "respond")

    workflow.add_edge("respond", END)

    return workflow.compile(checkpointer=get_checkpointer() if persistent else None)
