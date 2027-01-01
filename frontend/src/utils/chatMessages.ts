// Trasformazioni pure sui messaggi della chat usate da useChat.
import type {
  ApprovalRequest,
  ChatResponse,
  ExecutionTraceItem,
  FallbackReason,
  FormattedMessage,
  MessageVersion,
  PlanStructure,
  ProviderFallback,
  RollbackAction,
  StreamSnapshot,
  WebPrefetchData,
} from '../api/chat';
import type { UiBlock } from '../api/ui';
import { approvalRequest } from './approvalCard';
import { adaptChatResponseToMessage } from './messageAdapter';

/** Contenuto del pannello diagnostica: riflette l'ultima risposta dell'assistente. */
export interface ChatDiagnostics {
  activeTool?: string;
  activePlan?: string[];
  activePlanStructure?: PlanStructure;
  activeExecutionTrace?: ExecutionTraceItem[];
  activeRollbackTrace?: RollbackAction[];
  activeMode?: string;
  activeWebPrefetch?: WebPrefetchData;
}

interface DiagnosticsSource {
  tool_used?: string;
  plan_steps?: string[];
  plan_structure?: PlanStructure;
  execution_trace?: ExecutionTraceItem[];
  rollback_trace?: RollbackAction[];
  mode?: string;
  web_prefetch?: WebPrefetchData;
}

export function diagnosticsOf(source?: DiagnosticsSource): ChatDiagnostics {
  if (!source) return {};
  return {
    activeTool: source.tool_used,
    activePlan: source.plan_steps,
    activePlanStructure: source.plan_structure,
    activeExecutionTrace: source.execution_trace,
    activeRollbackTrace: source.rollback_trace,
    activeMode: source.mode,
    activeWebPrefetch: source.web_prefetch,
  };
}

export function lastAssistant(messages: FormattedMessage[]): FormattedMessage | undefined {
  return [...messages].reverse().find((m) => m.sender === 'assistant');
}

export function nowTime(): string {
  return new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}

export function extractMessageVersion(msg: FormattedMessage): MessageVersion {
  const { sender: _sender, versions: _versions, versionIndex: _versionIndex, ...version } = msg;
  return version;
}

/** In incognito, il primo messaggio che il backend ha ancora: dopo un `incognito_lost`, la domanda di quella risposta. */
export function incognitoFrom(messages: FormattedMessage[]): number {
  const lost = messages.map((m) => Boolean(m.incognito_lost)).lastIndexOf(true);
  if (lost < 0) return 0;
  const question = messages.slice(0, lost).map((m) => m.sender).lastIndexOf('user');
  return question < 0 ? lost : question;
}

/** `incognito_keep`: quanti messaggi prima di `upto` il backend ha. Gli errori e ciò che non è arrivato non li ha. */
export function incognitoKept(messages: FormattedMessage[], upto = messages.length): number {
  return messages.slice(incognitoFrom(messages), upto).filter((m) => !m.isError && !m.unsent).length;
}

/** Messaggio definitivo dalla risposta `final`: mantiene l'id del placeholder e il reasoning già ricevuto in streaming. */
export function finalizeMessage(response: ChatResponse, id: string, streamedReasoning?: string): FormattedMessage {
  const final = adaptChatResponseToMessage(response);
  return { ...final, id, reasoning_content: final.reasoning_content || streamedReasoning };
}

/**
 * Mette sul messaggio in generazione la richiesta di approvazione, con il passo di trace che porterà anche il `final` (che
 * sostituisce il messaggio: la scheda resta una). La stessa richiesta arrivata due volte non aggiunge un secondo passo.
 */
export function withApproval(msg: FormattedMessage, approval: ApprovalRequest): FormattedMessage {
  const { tool_name, arguments: args, message, ...request } = approval;
  const trace = msg.execution_trace ?? [];
  const known = trace.some((t) => t.request_id === request.request_id);
  return {
    ...msg,
    ...request,
    approval_required: true,
    approval_prompt: message,
    execution_trace: known ? trace : [...trace, { tool_name, args, approval_required: true, ...request }],
  };
}

/** Applica lo snapshot `sync` (stato accumulato, non un delta) al messaggio in generazione. */
export function applySnapshot(msg: FormattedMessage, snapshot: StreamSnapshot): FormattedMessage {
  const next: FormattedMessage = {
    ...msg,
    // Lo snapshot è lo stato accumulato, non un delta: se dice `''` (testo scartato da un `content_reset`) vale lui
    reasoning_content: snapshot.reasoning_content ?? msg.reasoning_content ?? '',
    content: snapshot.content ?? msg.content ?? '',
    mode: snapshot.mode || msg.mode,
    tool_used: snapshot.tool_used || msg.tool_used,
    plan_steps: snapshot.plan_steps || msg.plan_steps,
    plan_structure: snapshot.plan_structure || msg.plan_structure,
    execution_trace: snapshot.execution_trace || msg.execution_trace,
    ui_blocks: snapshot.ui_blocks?.length ? snapshot.ui_blocks : msg.ui_blocks,
    liveNote: snapshot.progress_note || msg.liveNote,
    metrics: snapshot.metrics || msg.metrics,
    fallbacks: snapshot.fallbacks?.length ? snapshot.fallbacks : msg.fallbacks,
  };
  return snapshot.approval ? withApproval(next, snapshot.approval) : next;
}

/** Aggiunge un blocco di `show_ui` al messaggio, una sola volta. */
export function withUiBlock(msg: FormattedMessage, block: UiBlock): FormattedMessage {
  return { ...msg, ui_blocks: [...(msg.ui_blocks ?? []).filter((b) => b.id !== block.id), block] };
}

/** L'opzione scelta di ogni blocco, dai messaggi nati da un pulsante. */
export function chosenOptions(messages: FormattedMessage[]): Map<string, string> {
  return new Map(messages.flatMap((m) => (m.ui_choice ? [[m.ui_choice.block_id, m.ui_choice.option_id] as const] : [])));
}

/**
 * Le risposte a un pulsante. Non si rigenerano: rimandare il testo del pulsante come messaggio scritto lo farebbe passare
 * per parola dell'utente.
 */
export function chosenAnswers(messages: FormattedMessage[]): Set<string> {
  const ids = new Set<string>();
  let chosen = false;
  for (const m of messages) {
    if (m.sender === 'user') chosen = Boolean(m.chosen);
    else if (chosen) ids.add(m.id);
  }
  return ids;
}

/** Aggiunge un ripiego al modello locale al messaggio, una sola volta per (da, a, motivo). */
export function withFallback(msg: FormattedMessage, note: ProviderFallback): FormattedMessage {
  const current = msg.fallbacks ?? [];
  const known = current.some((f) => f.from === note.from && f.to === note.to && f.reason === note.reason);
  return known ? msg : { ...msg, fallbacks: [...current, note] };
}

/** Avviso sotto la risposta per un cambio di provider. */
export function fallbackNotice(note: ProviderFallback): string {
  if (note.reason === 'gpu') return `GPU occupata da un gioco: risposta da ${note.to} invece di ${note.from}.`;
  return note.reason === 'budget'
    ? `Tetto di spesa raggiunto: risposta da ${note.to} invece di ${note.from}.`
    : `Dati non ammessi su ${note.from}: questo passo è andato a ${note.to}.`;
}

/** Rifare una risposta con il provider scelto: quello da cui il turno ha ripiegato, e cosa l'utente gli concede. */
export interface ProviderRedo {
  provider: string;
  model?: string;
  grant: FallbackReason[];
  /** La risposta da rifare ha usato dei tool: rifarla può ripetere ciò che hanno fatto. */
  repeatsTools?: boolean;
}

/**
 * La risposta è passata in tutto o in parte al modello locale: come rifarla con il provider scelto. I motivi già concessi restano,
 * altrimenti una risposta fermata prima dal livello e poi dal tetto rimbalzerebbe tra i due.
 */
export function providerRedo(msg: FormattedMessage): ProviderRedo | null {
  // Con la GPU occupata il provider scelto non può rispondere: niente da concedere
  const moved = msg.fallbacks?.filter((f) => f.reason !== 'gpu') ?? [];
  const provider = moved[0]?.from;
  if (!provider) return null;
  const grant = [...new Set(moved.filter((f) => f.from === provider).flatMap((f) => [...(f.granted ?? []), f.reason]))];
  const repeatsTools = Boolean(msg.execution_trace?.some((step) => !step.error && !step.approval_required));
  return { provider, model: msg.provider === provider ? msg.model : undefined, grant, repeatsTools };
}

/** Cosa succede rifacendo la risposta con quel provider: la conferma prima di farlo. */
export function redoWarning({ provider, grant, repeatsTools }: ProviderRedo): string {
  const effects = [
    grant.includes('label') &&
      `${provider} riceverà anche i dati privati della conversazione e quelli che l'agente legge per rispondere, come calendario e posta. I ricordi che ${provider} non può ricevere e i segreti riconosciuti restano esclusi.`,
    grant.includes('budget') && 'La risposta può superare il tetto di spesa.',
    repeatsTools && 'La richiesta riparte da capo: se la risposta di prima ha già fatto delle azioni, può ripeterle.',
  ].filter(Boolean);
  return `${effects.join(' ')} Vale solo per questa risposta.`;
}

/** Copia contenuto e reasoning nella versione `index`, così il carosello mostra la rigenerazione in corso. */
export function mirrorToVersion(msg: FormattedMessage, index: number): FormattedMessage {
  if (!msg.versions?.[index]) return msg;
  const versions = [...msg.versions];
  versions[index] = { ...versions[index], content: msg.content, reasoning_content: msg.reasoning_content };
  return { ...msg, versions };
}

/** Aggiorna i dati del web prefetch nel pannello diagnostica dagli eventi `retrieval`. */
export function webPrefetchFromEvent(
  current: WebPrefetchData | undefined,
  event: string,
  data: any,
  query: string
): WebPrefetchData | undefined {
  if (event === 'web_prefetch.started') {
    return { query: data.query || query, success: true, sources: [] };
  }
  if (event === 'web_prefetch.completed') {
    return { ...(current || { query, success: true }), provider_used: data.provider, latency_ms: data.latency_ms };
  }
  if (event === 'web_prefetch.skipped') {
    return { query: '', success: false, sources: [], error: 'sensitive', skipped_reason: data.reason, label: data.label };
  }
  return current;
}

/**
 * Dallo storico, per una richiesta di cui il server non dice lo stato (`approval_state`): se è seguita da altri messaggi
 * è già stata decisa (o è superata).
 */
export function markResolvedApprovals(messages: FormattedMessage[]): FormattedMessage[] {
  return messages.map((m, i) => (m.approval_required && !m.approval_state && i < messages.length - 1 ? { ...m, approval_resolved: true } : m));
}

/** La richiesta di approvazione `requestId` sta in questo messaggio (nei suoi campi o in un passo della trace). */
const hasApprovalRequest = (m: FormattedMessage, requestId: string) =>
  m.request_id === requestId || m.approval_state?.request_id === requestId || Boolean(m.execution_trace?.some((t) => t.request_id === requestId));

/**
 * La risposta di un turno ripreso ha preso il posto della richiesta (`replaces_message_id`): la richiesta esce dall'elenco e
 * la risposta ne prende l'id. La richiesta si riconosce dall'id salvato, o da `requestId` se è arrivata in streaming a
 * questa pagina, che le ha dato un id suo.
 */
export function takeRequestPlace(messages: FormattedMessage[], requestId?: string): FormattedMessage[] {
  const answer = messages.find((m) => m.replaces_message_id);
  if (!answer) return messages;
  const { replaces_message_id: replaced, ...rest } = answer;
  const isRequest = (m: FormattedMessage) => m.id === replaced || Boolean(requestId && approvalRequest(m)?.requestId === requestId);
  return messages.flatMap((m) => (m === answer ? [{ ...rest, id: replaced! }] : isRequest(m) ? [] : [m]));
}

/** Segna decisa la scheda di approvazione `requestId` (da un'altra scheda, dal pannello o dalla scheda stessa): nuovo stato, nessuna mutazione. */
export function markApprovalResolved(messages: FormattedMessage[], requestId: string, action: string): FormattedMessage[] {
  return messages.map((m) => (hasApprovalRequest(m, requestId) ? { ...m, approval_resolved: true, approval_action: action } : m));
}

/** Testo vero: un ragionamento o una risposta di soli spazi non riempie la bolla. */
export const hasText = (text?: string | null): boolean => Boolean(text && text.trim());

/**
 * Cosa dice l'indicatore di attesa del messaggio in corso: la riconnessione, l'ultima nota di avanzamento del modello
 * (ISS-64), o il tool che sta girando; null se niente.
 */
export function waitLabel(msg: FormattedMessage): string | null {
  if (msg.reconnecting) return 'Riconnessione…';
  if (hasText(msg.liveNote)) return msg.liveNote!.trim();
  if (msg.liveStep) return msg.liveStep.tool ? `In esecuzione: ${msg.liveStep.tool}…` : 'Esecuzione di un passo…';
  return null;
}
