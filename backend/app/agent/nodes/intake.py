from app.agent.state import AgentState
from app.memory import thread_store

TURN_RESULTS = ("error", "execution_trace", "rollback_trace", "reasoning_content", "memory_withheld", "approval_required",
                "request_id", "approval_prompt", "command_preview", "command_prefix", "risk_reason", "expires_at",
                "auto_review")


def intake_node(state: AgentState) -> AgentState:
    """Riceve il task; senza testo ma con immagini usa una richiesta di descrizione. Il messaggio dell'utente è già
    in `thread_store`, salvato da chi invoca il grafo. Lo stato resta salvato tra un turno e l'altro: il task creato
    dal turno precedente non è di questo."""
    task = state.get("task", "")
    images = state.get("images")
    if not task and images:
        task = "Analizza e descrivi l'immagine allegata."
        state["task"] = task
    state["delegated_task"] = None
    # Lo stato resta salvato tra un turno e l'altro: errore, traccia, ragionamento e richiesta di approvazione del turno
    # precedente non sono di questo (un turno fermato arriva alla risposta senza passare da chi li riscrive)
    for key in TURN_RESULTS:
        state[key] = None
    # Il piano strutturato resta nello stato salvato del thread: vale solo nel turno subito dopo averlo mostrato
    # (il pulsante "Esegui il piano" o una frase di esecuzione). Prima ogni turno act con `execute` (il default della
    # Web UI) rieseguiva un piano vecchio della conversazione.
    if not _plan_just_shown(state.get("context_thread_id") or state.get("thread_id")):
        state["plan_structure"] = None
        if state.get("plan"):
            state["plan"] = {k: v for k, v in state["plan"].items() if k != "plan_structure"}
    return state


def _plan_just_shown(thread_id) -> bool:
    """L'ultima risposta dell'agente nella conversazione è un piano strutturato non ancora eseguito."""
    if not thread_id:
        return False
    messages = thread_store.get_thread_messages(thread_id)
    last = next((m for m in reversed(messages) if m.get("sender") == "assistant"), None)
    return bool(last and last.get("plan_structure") and not last.get("execution_trace"))
