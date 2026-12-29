from typing import Any, Dict, List, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class UiChoiceRequest(BaseModel):
    """Il pulsante scelto in un blocco di `show_ui`: solo gli id, il testo lo prende il server."""
    model_config = ConfigDict(extra="forbid")

    block_id: str
    option_id: str


class ChatRequest(BaseModel):
    # Il testo scritto dall'utente, oppure `ui_choice`: mai tutti e due
    input: Optional[str] = None
    ui_choice: Optional[UiChoiceRequest] = None
    images: Optional[List[str]] = None
    thread_id: Optional[str] = None
    force_mode: Optional[Literal["chat", "ask", "act", "plan"]] = None
    # Ragionamento: `auto` lo decidono la modalità e la difficoltà; gli altri spostano ogni fase in basso o in alto
    # (app/agent/turn_reasoning.py)
    reasoning_effort: Optional[Literal["auto", "off", "low", "high", "max"]] = None
    execute: bool = False
    # Il modello si sceglie con il suo provider (docs/providers/PROVIDERS_DESIGN.md, 5.8.1). Vuoto = il predefinito
    provider: Optional[str] = None
    model: Optional[str] = None
    incognito: bool = False
    # Modalità della conversazione (docs/memory/CHAT_MODES_DESIGN.md), salvate prima del turno; None le lascia. Ignorate in
    # incognito, che è isolato e pulito
    isolated: Optional[bool] = None
    clean: Optional[bool] = None
    # Solo in incognito, a ogni messaggio: quanti messaggi (utente e agente, in ordine, senza gli errori) vengono prima di
    # questo. Il server dimentica quelli dopo (così si rigenera e si modifica); se ne ha meno lo dice `incognito_lost`.
    # None non toglie nulla
    incognito_keep: Optional[int] = Field(None, ge=0)
    web_search: Union[Literal["auto", "on", "off"], bool] = "auto"
    security_mode: Optional[Literal["safest", "normal", "auto", "dangerous"]] = "auto"
    # Se il turno diventa un task in background (W16): auto | always | never. None = il default del canale
    # (impostazioni `tasks.delegation_*`). Conta solo per il turno in streaming
    delegation: Optional[Literal["auto", "always", "never"]] = None
    # Livello minimo della conversazione (app.security.flows): vale per questo messaggio e per i successivi del thread.
    # None lascia quello già scelto (public se mai scelto)
    sensitivity: Optional[Literal["public", "internal", "private"]] = None
    # «Rifai con il provider scelto»: per questa sola risposta `provider` riceve dati oltre il suo livello, mai i segreti
    # (`label`), o supera il tetto di spesa (`budget`). Conta solo per il turno in streaming (app.security.provider_grant)
    provider_grant: Optional[List[Literal["label", "budget"]]] = None

    @model_validator(mode="after")
    def _text_or_choice(self) -> "ChatRequest":
        if self.ui_choice is None and self.input is None:
            raise ValueError("Serve 'input' oppure 'ui_choice'")
        if self.ui_choice is not None and (self.input or self.images):
            raise ValueError("'ui_choice' prende il posto del testo: senza 'input' e senza immagini")
        return self

    @model_validator(mode="after")
    def _grant_names_its_provider(self) -> "ChatRequest":
        if self.provider_grant and not self.provider:
            raise ValueError("'provider_grant' vale per un provider preciso: indica 'provider'")
        return self

    @field_validator("web_search", mode="before")
    @classmethod
    def _normalize_web_search(cls, v: Any) -> str:
        if v is True or v == "true" or v == "on":
            return "on"
        if v is False or v == "false" or v == "off":
            return "off"
        return "auto"

class ChatResponse(BaseModel):
    thread_id: Optional[str] = None
    mode: str
    provider: Optional[str] = None
    model: Optional[str] = None
    response: str
    # Il turno si è interrotto per un errore del modello: `response` è la frase per l'utente, `error` il motivo e
    # `isError` dice al client di mostrarla come errore (anche nella cronologia: viene salvata con is_error)
    error: Optional[str] = None
    isError: bool = False
    tool_used: Optional[str] = None
    plan_steps: Optional[List[str]] = None
    plan_structure: Optional[Dict[str, Any]] = None
    execution_trace: Optional[List[Dict[str, Any]]] = None
    # I blocchi che `show_ui` ha disegnato nel turno (app.ui.blocks), presi dalla traccia
    ui_blocks: Optional[List[Dict[str, Any]]] = None
    rollback_trace: Optional[List[Dict[str, Any]]] = None
    reasoning_content: Optional[str] = None
    web_prefetch: Optional[Dict[str, Any]] = None
    metrics: Optional[Dict[str, Any]] = None
    thread_title: Optional[str] = None
    # Sensibilità del turno: {"label", "untrusted", "reasons"} (app.security.flows.Tag)
    sensitivity: Optional[Dict[str, Any]] = None
    # Chiamate del turno andate al modello locale: [{"from", "to", "reason": "label" | "budget"}], senza ripetizioni, con
    # `granted` (i motivi che l'utente aveva già concesso) in una risposta rifatta con il provider scelto
    fallbacks: Optional[List[Dict[str, Any]]] = None
    # Ricordi di altri contesti esclusi perché il provider del turno non li può ricevere: {"count", "relevant", "labels"}
    memory_withheld: Optional[Dict[str, Any]] = None
    approval_required: Optional[bool] = None
    request_id: Optional[str] = None
    approval_prompt: Optional[str] = None
    command_preview: Optional[str] = None
    command_prefix: Optional[str] = None
    risk_reason: Optional[str] = None
    expires_at: Optional[str] = None
    # La richiesta in parole semplici, scritta dal codice (docs/security/APPROVALS_UX_CONTRACT.md)
    question: Optional[str] = None
    # La decisione del revisore della modalità auto sulla richiesta in attesa: {decision, reason, rule, phase, model,
    # provider, class, model_decision} (docs/security/AUTO_MODE_DESIGN.md 12.6)
    auto_review: Optional[Dict[str, Any]] = None
    security_mode: Optional[str] = None
    # Il turno ha creato un task e si chiude con la risposta fissa (`mode` vale "task"): {"task_id", "status", "request"}
    task: Optional[Dict[str, Any]] = None
    # Il task da cui nasce questa risposta (il risultato, un'approvazione chiesta dal task)
    task_id: Optional[str] = None
    # In incognito il server ha meno messaggi di quelli indicati da `incognito_keep`: true, altrimenti assente
    incognito_lost: Optional[bool] = None


class ThreadControlRequest(BaseModel):
    thread_id: str


class ThreadSummary(BaseModel):
    thread_id: str
    title: Optional[str] = None
    last_message: Optional[str] = None
    checkpoint_count: int
    is_active: bool = False
    queued: int = 0  # messaggi in coda del thread
    isolated: bool = False  # modalità della conversazione (docs/memory/CHAT_MODES_DESIGN.md)
    clean: bool = False


class SetThreadTitleRequest(BaseModel):
    title: str


class SwitchVersionRequest(BaseModel):
    version_index: int


class SaveVersionsDataRequest(BaseModel):
    versions: List[Dict[str, Any]]
    version_index: int


class ModelDetail(BaseModel):
    id: str
    is_vision: bool = False
    input_modalities: Optional[List[str]] = None
    # Finestra di contesto del modello in token, se il provider la dichiara (W23)
    context_window: Optional[int] = None
    status: Optional[str] = None
    is_loaded: bool = False
    is_loading: bool = False
    # Resta caricato accanto agli altri (seconda GPU): non è "il modello caricato" e caricarlo non ne scarica un altro
    is_persistent: bool = False
    # Dal watchdog delle risorse. would_block: in simulazione, il modello sarebbe bloccato
    available: bool = True
    would_block: bool = False
    availability_note: Optional[str] = None
    memory_class: Optional[str] = None


class LoadModelRequest(BaseModel):
    model: str


class ProviderModelsResponse(BaseModel):
    provider: str
    models: List[str]
    models_detail: Optional[List[ModelDetail]] = None


class ImageUploadResponse(BaseModel):
    url: str
    data_url: str
    filename: str
    width: Optional[int] = None
    height: Optional[int] = None


class ModelPriceRequest(BaseModel):
    """Prezzo di un modello, in dollari per milione di token."""
    input_per_mtok: float = Field(ge=0, allow_inf_nan=False)
    cached_per_mtok: float = Field(ge=0, allow_inf_nan=False)
    output_per_mtok: float = Field(ge=0, allow_inf_nan=False)


class SpendCeilingRequest(BaseModel):
    """Tetto di spesa mensile in dollari."""
    monthly_usd: float = Field(gt=0, allow_inf_nan=False)


class ResolveApprovalRequest(BaseModel):
    action: str = "approve"  # "approve" | "deny" | "approve_thread" | "approve_always"
    resolved_by: str = "user"


class PermissionItem(BaseModel):
    id: Optional[int] = None
    tool_name: str
    command_prefix: Optional[str] = None
    scope: str = "always"
    created_at: Optional[str] = None
    created_by: Optional[str] = "user"
    thread_id: Optional[str] = None

