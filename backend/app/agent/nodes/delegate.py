"""Dopo il router: un turno act o plan in streaming può diventare un task (T1_CONTRACT, punto 1; W16).

Chi avvia il turno dice se può delegare mettendo gli argomenti del turno in `config["configurable"]["delegate"]`: solo
il turno in streaming della Web UI o di un canale (`agent_runner.start_turn`), fuori dall'incognito. Il config
non resta nello stato salvato dal checkpointer, quindi un turno sincrono sullo stesso thread non eredita il permesso.

La scelta è `delegation`: `auto | always | never`, quella del messaggio o, senza, il default del canale (impostazioni
`tasks.delegation_*`). Con `auto` decide il modello del router (`effort`): vedi `should_delegate`.

Il turno che delega crea il task e va dritto a `respond` con la risposta fissa, senza altre chiamate al modello: niente
memoria, ricerca web né sottografo. La conversazione è subito libera; il task parte quando il turno ha salvato la
risposta (agent_runner).
"""
from typing import Any, Collection, Dict, Optional

from langchain_core.runnables import RunnableConfig

from app.agent.nodes.act import executes_shown_plan
from app.agent.state import AgentState
from app.agent.tool_groups import TASKS_GROUP, same_service_group
from app.channels.base import VOICE
from app.security import flows

DELEGATE = "delegate"
CONTINUE = "retrieve_memory"
DELEGATED_MODES = ("act", "plan")
# Gruppi di tool che rispondono in pochi secondi, senza servizi esterni: in una chiamata un lavoro breve che usa solo questi
# si fa subito ("quanto fa 17 per 23", "che impegni ho domani", "quanto consuma la casa"), invece di annunciarne l'esito dopo
SHORT_GROUPS = frozenset({"code", "memory", "calendar", "automations", "notes", "things", "trips", "watches"})
FIXED_REPLY = "Ci penso io: ti scrivo qui quando ho finito."


def delegate_options(config: Optional[RunnableConfig]) -> Optional[Dict[str, Any]]:
    return ((config or {}).get("configurable") or {}).get("delegate")


def should_delegate(setting: str, mode: Optional[str], effort: Optional[str], channel: Optional[str],
                    groups: Optional[Collection[str]] = None) -> bool:
    """Il turno diventa un task? `setting`: auto | always | never. `channel`: None = Web UI.
    `groups`: i gruppi di tool scelti dal router, None se non ha scelto.

    - Solo act e plan delegano; `never` mai; `always` sempre.
    - `auto`: plan delega; act delega se `effort` è "long" e resta nel turno se è "quick". Senza risposta del modello
      (`effort` None) la Web UI resta nel turno (l'utente guarda), ogni canale delega (nessuno guarda lo stream).
    - In una chiamata il silenzio pesa e un esito annunciato dopo spezza il discorso: delega anche una ricerca lunga (ask),
      e con `always` un lavoro breve con i soli `SHORT_GROUPS` resta nel turno."""
    if setting == "never":
        return False
    if channel == VOICE and mode == "ask":
        return effort == "long"
    if mode not in DELEGATED_MODES:
        return False
    if setting == "always":
        return not (channel == VOICE and effort == "quick" and groups is not None and all(map(_is_short, groups)))
    if mode == "plan":
        return True
    if effort == "long":
        return True
    if effort == "quick":
        return False
    return channel is not None


def _is_short(group: str) -> bool:
    """Un gruppo che risponde in pochi secondi: uno di `SHORT_GROUPS`, o il server MCP di un servizio della casa, che il
    router sceglie insieme a `things`."""
    return group in SHORT_GROUPS or same_service_group(group)


def delegation_of(state: AgentState, config: Optional[RunnableConfig]) -> Optional[Dict[str, Any]]:
    """`{setting, effort, delegated}` del turno, o None se il turno non può delegare (nessuna opzione nel config).
    Le eccezioni, che restano nel turno: un piano già mostrato all'utente (`executes_shown_plan`), e una richiesta sui
    task stessi (il router sceglie solo quel gruppo di tool): "ferma quel lavoro" in coda dietro al lavoro non serve."""
    options = delegate_options(config)
    if options is None:
        return None
    setting = options.get("delegation") or "auto"
    decision = state.get("route_decision") or {}
    effort = decision.get("effort")
    delegated = should_delegate(setting, state.get("mode"), effort, options.get("channel"), decision.get("tool_groups")) \
        and not executes_shown_plan(state) and decision.get("tool_groups") != [TASKS_GROUP]
    return {"setting": setting, "effort": effort, "delegated": delegated}


def delegate_choice(state: AgentState, config: RunnableConfig) -> str:
    decision = delegation_of(state, config)
    return DELEGATE if decision and decision["delegated"] else CONTINUE


def delegate_node(state: AgentState, config: RunnableConfig) -> AgentState:
    from app.tasks import manager

    # La decisione del router (modalità e ricerca web) la riusa il task, senza chiamarlo di nuovo
    options = {**(delegate_options(config) or {}), "route_decision": state.get("route_decision"), "images": state.get("images")}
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
