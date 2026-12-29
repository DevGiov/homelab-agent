from typing import Any, Dict, List, Optional, TypedDict


class AgentState(TypedDict, total=False):
    task: str
    images: Optional[List[str]]
    # La chiave del turno: il thread della conversazione, o `task:<id>` per un task (checkpointer e sessione suoi)
    thread_id: Optional[str]
    # La conversazione da cui vengono cronologia, riassunto e memoria quando non è `thread_id` (un task: quella di
    # partenza). Assente nei turni della conversazione
    context_thread_id: Optional[str]
    # Il task che il turno sta eseguendo (app.tasks), assente nei turni della conversazione
    task_id: Optional[str]
    # Il task creato da questo turno, che si chiude con la risposta fissa: {"task_id", "status", "request"}
    delegated_task: Optional[Dict[str, Any]]
    force_mode: Optional[str]
    # La scelta dell'utente sul ragionamento: auto, off, low, high, max (app.agent.turn_reasoning)
    reasoning_effort: Optional[str]
    # La difficoltà della richiesta decisa dal router: easy, normal, hard (None = non decisa)
    difficulty: Optional[str]
    # Il provider del turno (app.llm.providers.turn_provider_var) e il modello scelto (None = il predefinito)
    provider: Optional[str]
    model: Optional[str]
    execute: Optional[bool]
    web_search: Optional[Any]
    web_prefetch_data: Optional[Dict[str, Any]]
    web_prefetch_metadata: Optional[Dict[str, Any]]
    routing_context: Optional[str]
    memory_context: Optional[str]
    previous_mode: Optional[str]
    last_tool_used: Optional[str]
    # I tool chiamati nelle ultime risposte del thread: il passo nativo li invia sempre (W14)
    recent_tools: Optional[List[str]]
    route_decision: Optional[Dict[str, Any]]
    # La decisione del router presa dal turno che ha creato il task: il task la riusa senza chiamare il router
    preset_route: Optional[Dict[str, Any]]
    mode: str
    plan: Dict[str, Any]
    plan_structure: Optional[Dict[str, Any]]
    tool_result: Optional[Any]
    execution_trace: Optional[List[Dict[str, Any]]]
    rollback_trace: Optional[List[Dict[str, Any]]]
    final_response: str
    reasoning_content: Optional[str]
    # Il motivo per cui il modello non ha completato il turno: la risposta è una frase di errore, non una risposta
    error: Optional[str]
    incognito: Optional[bool]
    approval_required: Optional[bool]
    request_id: Optional[str]
    approval_prompt: Optional[str]
    command_preview: Optional[str]
    command_prefix: Optional[str]
    risk_reason: Optional[str]
    # Scadenza ISO della richiesta di approvazione (chat e task: un'ora; una run la allunga con bind_to_run)
    expires_at: Optional[str]
    # La decisione del revisore della modalità auto sulla richiesta in attesa (app.security.auto_review), se c'è
    auto_review: Optional[Dict[str, Any]]
    security_mode: Optional[str]
    # Id del canale da cui arriva il turno (app.channels); None per la Web UI, `voice` per una sua chiamata
    channel: Optional[str]
    # Nome e stanza del dispositivo che ha chiesto il turno (app.devices): dati per il modello, non istruzioni
    device: Optional[Dict[str, str]]
    # Sensibilità (app.security.flows, Tag.to_dict): di tutto ciò che il turno ha in contesto, e della parte che vede
    # il router (richiesta e ultimi messaggi, senza la memoria)
    tag: Optional[Dict[str, Any]]
    routing_tag: Optional[Dict[str, Any]]
    # La sola richiesta (livello della conversazione, rilevatori, immagini): con `routing_tag` e `routing_context` è ciò
    # che può leggere la chiamata che riscrive un'uscita di dati senza la memoria (AgentLoop._clean_call)
    request_tag: Optional[Dict[str, Any]]
    # La richiesta è il testo di un pulsante di `show_ui` scelto ({"untrusted": bool}); None per un messaggio scritto
    request_choice: Optional[Dict[str, Any]]
    # Ricordi di altri contesti esclusi perché il provider del turno non può riceverli (design 9.7):
    # {"count", "relevant", "labels"}; assente se non è stato escluso nulla
    memory_withheld: Optional[Dict[str, Any]]
