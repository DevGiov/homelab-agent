import type { ApprovalAction } from './approvals';
import type { AutoApproved, AutoReview } from './security';
import { apiUrl, errorFromResponse, fetchWithKey, http } from './http';
import { readSseEvents } from './sse';
import type { SensitivityLevel, SensitivityTag } from '../utils/sensitivity';
import type { TaskRef } from './tasks';
import type { ReasoningUsed } from '../utils/reasoning';
import type { UiBlock, UiChoiceRef } from './ui';

export type AgentMode = 'chat' | 'ask' | 'act' | 'plan';

export type SecurityMode = 'safest' | 'normal' | 'auto' | 'dangerous';

export type WebSearchMode = 'auto' | 'on' | 'off';

/** Se il turno diventa un task in background: `auto` lo decide il modello, `always` sempre, `never` mai (W16). */
export type DelegationMode = 'auto' | 'always' | 'never';

export interface WebPrefetchSource {
  title: string;
  url: string;
  snippet?: string;
  score?: number;
  engine?: string;
}

export interface WebPrefetchData {
  query: string;
  success: boolean;
  provider_used?: string;
  latency_ms?: number;
  sources?: WebPrefetchSource[];
  summary_text?: string;
  error?: string;
  /** Ricerca preventiva non eseguita perché la conversazione contiene dati riservati. */
  skipped_reason?: string;
  label?: string;
}

export type ReasoningEffort = 'auto' | 'off' | 'low' | 'high' | 'max';

export interface ChatRequest {
  /** Il messaggio scritto; manca con `ui_choice`. */
  input?: string;
  /** Il pulsante di un blocco di `show_ui`: il testo lo prende il server. */
  ui_choice?: UiChoiceRef;
  thread_id?: string;
  force_mode?: AgentMode;
  /** Assente = "auto": decidono la difficoltà del turno e la modalità. */
  reasoning_effort?: ReasoningEffort;
  execute?: boolean;
  /** Il provider del modello scelto; vuoto = il provider predefinito. */
  provider?: string;
  model?: string;
  incognito?: boolean;
  /** Si salvano nella conversazione prima del turno; assenti lasciano quello che c'è. Con `incognito` si ignorano. */
  isolated?: boolean;
  clean?: boolean;
  /** Solo in incognito, a ogni turno: quanti messaggi della conversazione vengono prima di quello inviato. */
  incognito_keep?: number;
  web_search?: WebSearchMode;
  images?: string[];
  security_mode?: SecurityMode;
  /** Delegazione al task in background di questo messaggio; senza, vale il default del canale (impostazioni dei task). */
  delegation?: DelegationMode;
  /** Livello minimo della conversazione: vale per questo messaggio e i successivi del thread. */
  sensitivity?: SensitivityLevel;
  /** «Rifai con il provider scelto»: per questa sola risposta `provider` va oltre il suo livello (`label`) o il tetto di spesa (`budget`). */
  provider_grant?: FallbackReason[];
}

/** Com'è adesso la richiesta di un messaggio, secondo il server. `gone`: non la conosce più, vale come decisa. */
export interface ApprovalState {
  request_id: string;
  status: 'pending' | 'approved' | 'denied' | 'expired' | 'gone';
  action?: ApprovalAction | null;
  at?: string | null;
  expires_at?: string | null;
  /** La domanda in parole semplici. */
  question?: string | null;
}

/** La scelta dell'utente sul passo che una richiesta aveva fermato. */
export interface UserDecision {
  action: ApprovalAction;
  at?: string | null;
}

export interface ExecutionTraceItem {
  step_id?: number | string;
  tool_name: string;
  args?: Record<string, any>;
  output?: any;
  result?: any;
  error?: string;
  reasoning?: string;
  /** Ciò che il modello ha scritto prima di chiamare i tool di questo passo (nota di avanzamento, ISS-64). */
  note?: string;
  /** Quante immagini ha restituito il tool: il modello le ha guardate nel turno, qui non arrivano. */
  images?: number;
  execution_time_ms?: number;
  sandboxed?: boolean;
  timestamp?: string;
  approval_required?: boolean;
  request_id?: string;
  approval_prompt?: string;
  command_preview?: string;
  command_prefix?: string;
  risk_reason?: string;
  /** La richiesta in parole semplici: "Accendo Led letto?". */
  question?: string;
  /** Il passo che era in attesa è stato autorizzato o rifiutato dall'utente. */
  user_decision?: UserDecision | null;
  /** Scadenza ISO della richiesta di approvazione. */
  expires_at?: string;
  /** Parere del revisore della modalità Auto su questa richiesta. */
  auto_review?: AutoReview | null;
  /** Il passo è stato eseguito perché il revisore ha approvato. */
  auto_approved?: AutoApproved | null;
  /** Argomenti riscritti senza i dati riservati del turno (backend: AgentLoop._clean_call). */
  clean_rewrite?: { original_args: Record<string, any>; label: string; turn_label: string };
}

export interface PlanNode {
  id: string;
  tool_name: string;
  args?: Record<string, any>;
  depends_on?: string[];
  description?: string;
  status?: 'pending' | 'running' | 'success' | 'failed' | 'rolled_back';
  output_var?: string;
}

export interface PlanStructure {
  goal?: string;
  nodes?: PlanNode[];
  edges?: Array<{ from: string; to: string }>;
}

export interface RollbackAction {
  tool_name: string;
  args?: Record<string, any>;
  status?: string;
  timestamp?: string;
  error?: string;
}

/** I blocchi del prompt che il backend stima (token): vedi `app/agent/context_usage.py`. */
export type ContextPartKey = 'system_tools' | 'profile' | 'summary' | 'recent' | 'memory' | 'tool_results' | 'request';

/** Quanto contesto usa il turno (W23): il prompt più grande contro la finestra del modello, e i blocchi stimati. */
export interface ContextUsage {
  /** Finestra di contesto del modello in token; null se il provider non la dichiara. */
  window: number | null;
  /** Il prompt più grande del turno (token del server, o la somma delle parti se `estimated`). */
  used: number;
  estimated?: boolean;
  parts: Partial<Record<ContextPartKey, number>>;
  /** Messaggi non ancora riassunti, quanti stanno nel prompt, e se il riassunto si aggiorna da solo. */
  history?: { in_prompt: number; unsummarized: number; autocompact: boolean };
}

export interface StreamMetrics {
  prompt_tokens?: number;
  completion_tokens?: number;
  total_tokens?: number;
  duration_s?: number;
  llm_duration_s?: number;
  tok_per_s?: number;
  context_usage?: ContextUsage;
  reasoning?: ReasoningUsed;
}

export type FallbackReason = 'label' | 'budget' | 'gpu';

/** Una chiamata del turno è andata a un altro provider: al locale (`budget`: tetto di spesa, `label`: dati non ammessi) o a un cloud (`gpu`: un gioco occupa la GPU). */
export interface ProviderFallback {
  from: string;
  to: string;
  reason: FallbackReason;
  /** In una risposta rifatta: cosa l'utente aveva già concesso al provider scelto. */
  granted?: FallbackReason[];
}

export interface ChatResponse {
  thread_id: string | null;
  mode: AgentMode | string;
  provider?: string;
  model?: string;
  response: string;
  tool_used?: string;
  plan_steps?: string[];
  plan_structure?: PlanStructure;
  execution_trace?: ExecutionTraceItem[];
  /** Le interfacce che la risposta ha mostrato (`show_ui`). */
  ui_blocks?: UiBlock[] | null;
  rollback_trace?: RollbackAction[];
  reasoning_content?: string;
  web_prefetch?: WebPrefetchData;
  metrics?: StreamMetrics;
  thread_title?: string;
  error?: string | null;
  /** La risposta è un errore del modello (messaggio per l'utente in `response`). */
  isError?: boolean;
  approval_required?: boolean;
  request_id?: string;
  approval_prompt?: string;
  command_preview?: string;
  command_prefix?: string;
  risk_reason?: string;
  /** Scadenza ISO della richiesta di approvazione, mostrata sulla scheda. */
  expires_at?: string;
  question?: string;
  /** La risposta di un turno ripreso ha preso il posto (e l'id) del messaggio con la richiesta. */
  replaces_message_id?: string | null;
  auto_review?: AutoReview | null;
  security_mode?: SecurityMode;
  /** Sensibilità del turno: etichetta, non attendibilità e motivi. */
  sensitivity?: SensitivityTag;
  fallbacks?: ProviderFallback[] | null;
  memory_withheld?: MemoryWithheld | null;
  /** Un messaggio in coda parte subito dopo questo turno: la UI si ricollega al thread. */
  queued_next?: boolean;
  /** Il turno ha creato un task (`mode` vale `task`): la risposta è solo la presa in carico. */
  task?: TaskRef | null;
  /** Il messaggio nasce da un task (la presa in carico o il risultato). */
  task_id?: string | null;
  /** La conversazione in incognito era scaduta: il backend non ricorda i messaggi prima di questo turno. */
  incognito_lost?: boolean;
}

export interface MessageVersion {
  id: string;
  content: string;
  timestamp: string;
  mode?: AgentMode | string;
  tool_used?: string;
  reasoning?: string;
  plan_steps?: string[];
  plan_structure?: PlanStructure;
  execution_trace?: ExecutionTraceItem[];
  ui_blocks?: UiBlock[] | null;
  /** Solo sui messaggi dell'utente nati da un pulsante. */
  chosen?: boolean;
  ui_choice?: UiChoiceRef;
  rollback_trace?: RollbackAction[];
  reasoning_content?: string;
  web_prefetch?: WebPrefetchData;
  metrics?: StreamMetrics;
  isError?: boolean;
  provider?: string;
  model?: string;
  reasoningEffort?: ReasoningEffort;
  images?: string[];
  approval_required?: boolean;
  request_id?: string;
  approval_prompt?: string;
  command_preview?: string;
  command_prefix?: string;
  risk_reason?: string;
  expires_at?: string;
  auto_review?: AutoReview | null;
  question?: string;
  /** Lo stato della richiesta letto con la cronologia; assente in incognito e nei messaggi di questa pagina. */
  approval_state?: ApprovalState;
  /** Decisa da questa pagina (la cronologia non è ancora riletta). */
  approval_resolved?: boolean;
  approval_action?: string;
  security_mode?: SecurityMode;
  sensitivity?: SensitivityTag;
  /** Senza ripetizioni: una per (da, a, motivo). */
  fallbacks?: ProviderFallback[] | null;
  memory_withheld?: MemoryWithheld | null;
  task?: TaskRef | null;
  task_id?: string | null;
}

export interface FormattedMessage extends MessageVersion {
  sender: 'user' | 'assistant';
  versions?: MessageVersion[];
  versionIndex?: number;
  /** Solo sui messaggi dell'utente mandati da qui: come è partito il turno, per rifarlo allo stesso modo. */
  incognito?: boolean;
  webSearch?: WebSearchMode;
  /** Mandato da qui e mai arrivato al backend (in incognito non si conta). */
  unsent?: boolean;
  /** Prima di questa risposta l'agente in incognito ha perso i messaggi. */
  incognito_lost?: boolean;
  /** Solo fra il `final` e il riordino dei messaggi: la richiesta di cui questa risposta prende il posto. */
  replaces_message_id?: string;
  /** Solo mentre il turno è in corso: il passo di un tool che sta girando (evento `step`). */
  liveStep?: { tool?: string; summary?: string };
  /** Solo mentre il turno è in corso: l'ultima nota di avanzamento del modello (evento `progress`). */
  liveNote?: string;
  /** Solo mentre il turno è in corso: lo stream è caduto e la UI si sta riagganciando. */
  reconnecting?: boolean;
}

/** Stato accumulato del turno, inviato all'aggancio a uno stream già avviato. */
export interface StreamSnapshot {
  status?: string;
  mode?: string;
  tool_used?: string;
  reasoning_content?: string;
  content?: string;
  execution_trace?: ExecutionTraceItem[];
  ui_blocks?: UiBlock[];
  plan_steps?: string[];
  plan_structure?: PlanStructure;
  is_paused?: boolean;
  metrics?: StreamMetrics;
  fallbacks?: ProviderFallback[];
  /** L'ultima nota di avanzamento del modello, per chi si riaggancia. */
  progress_note?: string | null;
  approval?: ApprovalRequest | null;
}

/** Il messaggio non è partito: il thread aveva un turno attivo e l'invio è andato in coda (posizione da 1). */
export interface QueuedEvent {
  thread_id: string;
  queue_id: string;
  position: number;
}

/** Ricordi di altri contesti esclusi perché il provider del turno non può riceverli (SENSITIVITY_DESIGN 9.7). */
export interface MemoryWithheld {
  count: number;
  relevant: number;
  labels: string[];
  /** Il provider di ripiego, che riceve tutto: con lui "Rispondi in locale" rigenera la risposta. */
  local_provider?: string | null;
}

/** Passo di un tool nel turno (evento `step`): `start` all'inizio, `end` alla fine con l'esito. */
export interface StepEvent {
  phase: 'start' | 'end';
  index?: number;
  tool?: string;
  summary?: string;
  ok?: boolean;
}

/** La richiesta su cui il turno si sta sospendendo (evento `approval_required`, e `approval` nello `sync`). */
export interface ApprovalRequest {
  tool_name: string;
  arguments?: Record<string, any>;
  message?: string;
  request_id: string;
  command_preview?: string;
  command_prefix?: string;
  risk_reason?: string;
  expires_at?: string;
  auto_review?: AutoReview | null;
  question?: string;
}

/** Il piano in esecuzione (evento `plan`), con lo stato dei passi in `plan_structure.nodes`. */
export interface PlanEvent {
  plan_steps?: string[];
  plan_structure?: PlanStructure;
}

/** Nota di avanzamento (evento `progress`): ciò che il modello ha scritto prima delle chiamate del passo `index`. */
export interface ProgressEvent {
  text: string;
  index?: number;
}

export interface StreamHandlers {
  /** La richiesta è arrivata: il backend ha risposto e lo stream si apre. */
  onOpen?: () => void;
  /** Ogni evento decodificato, prima del suo handler (il tipo, es. `content` o `queued`). */
  onEvent?: (type: string) => void;
  /** Byte ricevuti dallo stream, anche solo un `: ping`. */
  onActivity?: () => void;
  onMode?: (mode: string) => void;
  /** Il testo già trasmesso è stato scartato: il contenuto del messaggio riparte da zero. */
  onContentReset?: () => void;
  onStep?: (step: StepEvent) => void;
  onProgress?: (progress: ProgressEvent) => void;
  onPlan?: (plan: PlanEvent) => void;
  /** Un'interfaccia mostrata dal turno (evento `ui_block`). */
  onUiBlock?: (block: UiBlock) => void;
  onApproval?: (approval: ApprovalRequest) => void;
  /** Pausa o ripresa decise altrove (`paused`, `running`, `stopped`). */
  onStatus?: (status: string) => void;
  onReasoning?: (delta: string) => void;
  onContent?: (delta: string) => void;
  onFinal?: (response: ChatResponse) => void;
  onRetrieval?: (event: string, data: any) => void;
  onMetrics?: (metrics: StreamMetrics) => void;
  onSync?: (snapshot: StreamSnapshot) => void;
  onFallback?: (fallback: ProviderFallback) => void;
  onQueued?: (queued: QueuedEvent) => void;
}

/** Errore dichiarato dal backend dentro lo stream (evento `error`) o dal client che non può leggerlo: non si riprova. */
export class StreamError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'StreamError';
  }
}

async function consumeStream(response: Response, handlers: StreamHandlers): Promise<void> {
  if (!response.ok) throw await errorFromResponse(response);
  if (!response.body) throw new StreamError('ReadableStream non supportato da questo browser.');
  handlers.onOpen?.();

  for await (const event of readSseEvents(response.body, handlers.onActivity)) {
    handlers.onEvent?.(event.type);
    switch (event.type) {
      case 'mode':
        handlers.onMode?.(event.mode);
        break;
      case 'content_reset':
        handlers.onContentReset?.();
        break;
      case 'step':
        handlers.onStep?.({ phase: event.phase, index: event.index, tool: event.tool, summary: event.summary, ok: event.ok });
        break;
      case 'progress':
        handlers.onProgress?.({ text: event.text, index: event.index });
        break;
      case 'plan':
        handlers.onPlan?.({ plan_steps: event.plan_steps, plan_structure: event.plan_structure });
        break;
      case 'ui_block':
        handlers.onUiBlock?.(event.block);
        break;
      case 'approval_required':
        handlers.onApproval?.(event);
        break;
      case 'status':
        handlers.onStatus?.(event.status);
        break;
      case 'sync':
        handlers.onSync?.(event);
        break;
      case 'reasoning':
        handlers.onReasoning?.(event.delta);
        break;
      case 'content':
        handlers.onContent?.(event.delta);
        break;
      case 'retrieval':
        handlers.onRetrieval?.(event.event, event.data);
        break;
      case 'metrics':
        handlers.onMetrics?.(event.metrics);
        break;
      case 'provider_fallback':
        handlers.onFallback?.({ from: event.from, to: event.to, reason: event.reason });
        break;
      case 'queued':
        handlers.onQueued?.({ thread_id: event.thread_id, queue_id: event.queue_id, position: event.position });
        break;
      case 'final':
        // Il backend mette `queued_next` (T0_CONTRACT.md) e `replaces_message_id` (APPROVALS_UX_CONTRACT.md) sull'evento,
        // accanto a `response`
        handlers.onFinal?.({
          ...event.response,
          ...(event.queued_next === undefined ? {} : { queued_next: Boolean(event.queued_next) }),
          ...(event.replaces_message_id ? { replaces_message_id: event.replaces_message_id } : {}),
        });
        break;
      case 'error':
        throw new StreamError(event.error || 'Errore durante la generazione');
    }
  }
}

export const isAbort = (err: unknown) => err instanceof DOMException && err.name === 'AbortError';

/**
 * Avvia un turno in streaming. La promise fallisce su errore HTTP, di rete o evento `error`
 * del backend; un abort tramite `signal` la chiude senza errore.
 */
export async function sendStreamMessage(req: ChatRequest, handlers: StreamHandlers, signal?: AbortSignal): Promise<void> {
  try {
    const response = await fetchWithKey(apiUrl('/invoke_stream'), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(req),
      signal,
    });
    await consumeStream(response, handlers);
  } catch (err) {
    if (!isAbort(err)) throw err;
  }
}

/** Si riaggancia allo stream di un turno ancora in corso (es. dopo un reload della pagina); stesso contratto di `sendStreamMessage`. */
export async function attachToThreadStream(threadId: string, handlers: StreamHandlers, signal?: AbortSignal): Promise<void> {
  try {
    const response = await fetchWithKey(apiUrl(`/threads/${encodeURIComponent(threadId)}/stream`), { signal });
    await consumeStream(response, handlers);
  } catch (err) {
    if (!isAbort(err)) throw err;
  }
}

export function stopChatStream(threadId: string): Promise<{ status: string }> {
  return http.post('/chat/stop', { thread_id: threadId });
}

export function pauseChatStream(threadId: string): Promise<{ status: string }> {
  return http.post('/chat/pause', { thread_id: threadId });
}

export function resumeChatStream(threadId: string): Promise<{ status: string }> {
  return http.post('/chat/resume', { thread_id: threadId });
}
