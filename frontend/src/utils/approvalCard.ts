// La richiesta di approvazione di un messaggio: cosa chiede, com'è andata, i suoi motivi, perché non si può più decidere
// (404, 409, 410) e la sua scadenza.
import type { ApprovalAction } from '../api/approvals';
import type { FormattedMessage } from '../api/chat';
import { ApiError } from '../api/http';
import type { AutoReview } from '../api/security';
import { isThingApproval } from './onceApproval';
import { describeDestination, parseFlowCapability } from './sensitivity';

export interface ApprovalRequestInfo {
  requestId: string;
  toolName: string;
  argumentsData?: Record<string, any>;
  commandPreview?: string;
  commandPrefix?: string;
  riskReason?: string;
  autoReview?: AutoReview | null;
  expiresAt?: string | null;
  /** La frase del server; assente in un messaggio vecchio o in incognito. */
  question?: string;
}

/**
 * La richiesta di approvazione del messaggio: dai suoi campi, dall'ultimo passo della traccia (lì il turno si è fermato) o
 * dallo stato che manda il server. Un passo con `user_decision` è già stato deciso: il messaggio è la risposta.
 */
export function approvalRequest(msg: FormattedMessage): ApprovalRequestInfo | null {
  const last = msg.execution_trace?.[msg.execution_trace.length - 1];
  const step = last?.approval_required && !last.user_decision ? last : undefined;
  if (!msg.approval_required && !step && !msg.approval_state) return null;
  const requestId = msg.request_id || step?.request_id || msg.approval_state?.request_id;
  if (!requestId) return null;
  return {
    requestId,
    toolName: msg.tool_used || step?.tool_name || 'tool',
    argumentsData: step?.args,
    commandPreview: msg.command_preview || step?.command_preview,
    commandPrefix: msg.command_prefix || step?.command_prefix,
    riskReason: msg.risk_reason || step?.risk_reason || msg.approval_prompt,
    autoReview: msg.auto_review || step?.auto_review,
    expiresAt: msg.expires_at || step?.expires_at || msg.approval_state?.expires_at,
    question: msg.question || step?.question || msg.approval_state?.question || undefined,
  };
}

export type ApprovalOutcome = 'approved' | 'denied' | 'expired' | 'gone';

export interface ApprovalDecision {
  outcome: ApprovalOutcome;
  /** La scelta fatta, se si sa. */
  action?: ApprovalAction;
}

export function outcomeOfAction(action?: string | null): ApprovalOutcome {
  if (action === 'deny') return 'denied';
  return action?.startsWith('approve') ? 'approved' : 'gone';
}

/** Com'è andata la richiesta del messaggio; `null` se aspetta ancora. Il server, se ha deciso, vale più di questa pagina. */
export function approvalDecision(msg: FormattedMessage): ApprovalDecision | null {
  const state = msg.approval_state;
  const local = msg.approval_resolved ? (msg.approval_action as ApprovalAction | undefined) : undefined;
  if (state && state.status !== 'pending') return { outcome: state.status, action: state.action ?? local };
  return msg.approval_resolved ? { outcome: outcomeOfAction(local), action: local } : null;
}

export const DECISION_LABELS: Record<ApprovalOutcome, string> = {
  approved: 'Autorizzato',
  denied: 'Rifiutato',
  expired: 'Scaduta',
  gone: 'Chiusa',
};

/** La domanda della scheda. Senza la frase del server se ne fa una con ciò che c'è: il testo tecnico non si mostra. */
export function approvalQuestion(request: Pick<ApprovalRequestInfo, 'question' | 'toolName' | 'commandPrefix' | 'commandPreview' | 'argumentsData'>): string {
  const { question, toolName, commandPrefix, commandPreview, argumentsData } = request;
  if (question) return question;
  const flow = parseFlowCapability(commandPrefix);
  if (flow) return `Invio questi dati verso ${describeDestination(flow.destination)}?`;
  if (isThingApproval(toolName, commandPrefix) && commandPreview) return commandPreview;
  if (commandPrefix?.startsWith('net:')) return `Mi collego a ${commandPrefix.slice(4).trim()}?`;
  if (argumentsData?.command || argumentsData?.cmd) return 'Eseguo questo comando?';
  if (typeof argumentsData?.code === 'string') return 'Eseguo questo codice?';
  return `Uso ${toolName}?`;
}

/** Il motivo dell'uscita di dati in una scheda unica (tool e uscita di dati insieme): una riga che comincia così. */
const DATA_EXIT_REASON_PREFIX = 'Uscita di dati: ';

// Frasi fisse del backend che vanno sempre mostrate: chi la chiede (un dispositivo, un'automazione, un lavoro in
// background) e il testo venuto da contenuto esterno. Tranne la prima, stanno in coda al motivo
const ASKED_BY_DEVICE = /La chiede il dispositivo .*?chiunque sia lì\./;
const NOTICE_STARTS = ['ATTENZIONE', 'Il turno ha letto contenuto non attendibile', "La chiede l'automazione", 'La chiede un lavoro in background'];

/**
 * I motivi di una richiesta. `dataExit`: la riga dell'uscita di dati di una scheda unica, senza il prefisso. `notices`: gli
 * avvisi che restano in vista. `reasons`: il resto, uno per riga.
 */
export function splitApprovalReasons(riskReason?: string | null): { reasons: string[]; notices: string[]; dataExit: string | null } {
  const lines = (riskReason || '').split('\n').map((l) => l.trim()).filter(Boolean);
  const exitLine = lines.find((l) => l.startsWith(DATA_EXIT_REASON_PREFIX));
  const reasons: string[] = [];
  const notices: string[] = [];
  for (const line of lines) {
    if (line === exitLine) continue;
    const device = line.match(ASKED_BY_DEVICE)?.[0];
    if (device) notices.push(device);
    const rest = device ? line.replace(device, '').trim() : line;
    const starts = NOTICE_STARTS.map((start) => rest.indexOf(start)).filter((at) => at >= 0);
    const cut = starts.length ? Math.min(...starts) : rest.length;
    if (cut < rest.length) notices.push(rest.slice(cut));
    const reason = rest.slice(0, cut).trim();
    if (reason) reasons.push(reason);
  }
  return { reasons, notices, dataExit: exitLine ? exitLine.slice(DATA_EXIT_REASON_PREFIX.length) : null };
}

/** Perché la richiesta non si può più decidere: la risposta del backend (404, 409 già risolta, 410) o la scadenza. */
export interface ClosedApproval {
  code: 'not_found' | 'already_resolved' | 'expired';
  /** Per already_resolved: l'azione registrata (approved | denied). */
  action?: string;
  expiresAt?: string | null;
  /** La frase del server, se la manda. */
  message?: string;
}

/** 404 id sconosciuto, 409 `already_resolved`, 410 scaduta. Un altro 409 (turno in corso) non chiude la scheda. */
export function closedFromError(err: unknown): ClosedApproval | null {
  if (!(err instanceof ApiError)) return null;
  const detail = (err.detail && typeof err.detail === 'object' ? err.detail : {}) as Record<string, unknown>;
  const code = typeof detail.code === 'string' ? detail.code : null;
  const message = typeof detail.message === 'string' ? detail.message : undefined;
  if (code === 'already_resolved') {
    return { code, message, action: typeof detail.action === 'string' ? detail.action : undefined };
  }
  if (code === 'expired' || (!code && err.status === 410)) {
    return { code: 'expired', message, expiresAt: typeof detail.expires_at === 'string' ? detail.expires_at : null };
  }
  if (code === 'not_found' || (!code && err.status === 404)) return { code: 'not_found', message };
  return null;
}

function formatWhen(date: Date, now: Date): string {
  const time = new Intl.DateTimeFormat('it-IT', { hour: '2-digit', minute: '2-digit' }).format(date);
  if (date.toDateString() === now.toDateString()) return `alle ${time}`;
  const day = new Intl.DateTimeFormat('it-IT', { day: 'numeric', month: 'short' }).format(date);
  return `il ${day} alle ${time}`;
}

/** Scadenza da mostrare: "Scade alle 22:38" (o con il giorno, se non è oggi), "Scaduta ..." quando è passata. */
export function formatApprovalDeadline(iso: string, now: Date): { label: string; expired: boolean } | null {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return null;
  const expired = date.getTime() <= now.getTime();
  return { label: `${expired ? 'Scaduta' : 'Scade'} ${formatWhen(date, now)}`, expired };
}

const RESOLVED_LABELS: Record<string, string> = { approved: 'approvata', denied: 'rifiutata' };
const ASK_AGAIN = "Chiedi di nuovo all'agente se serve ancora.";

/** Il testo della scheda chiusa: dice quale dei tre casi è. */
export function closedMessage(closed: ClosedApproval, now: Date, fallbackExpiresAt?: string | null): string {
  if (closed.code === 'not_found') return `Richiesta non trovata: il backend non la conosce più. ${ASK_AGAIN}`;
  if (closed.code === 'already_resolved') {
    const label = closed.action ? RESOLVED_LABELS[closed.action] : undefined;
    return `Richiesta già risolta${label ? ` (${label})` : ''}. Non accetta altre decisioni.`;
  }
  const date = new Date(closed.expiresAt || fallbackExpiresAt || '');
  const when = Number.isNaN(date.getTime()) ? '' : ` ${formatWhen(date, now)}`;
  return `Richiesta scaduta${when}: il tool non è stato eseguito. ${ASK_AGAIN}`;
}

/** Che cosa vale la scelta fatta: si legge aprendo la riga di una richiesta decisa. */
export function decisionText(request: ApprovalRequestInfo, action: ApprovalAction): string {
  const { toolName, commandPrefix, commandPreview, argumentsData, riskReason } = request;
  const isThing = isThingApproval(toolName, commandPrefix);
  const flow = parseFlowCapability(commandPrefix);
  const combined = !flow && splitApprovalReasons(riskReason).dataExit !== null;
  const prefix = shownPrefix(commandPrefix, commandPreview || argumentsData?.command || argumentsData?.cmd);
  if (action === 'deny') return isThing ? "Rifiutata: l'azione non è stata fatta." : 'Rifiutata: il tool non è stato eseguito.';
  if (action === 'approve') {
    if (isThing) return 'Confermata: vale per questa sola volta.';
    return combined ? 'Tool e uscita di dati autorizzati per questa sola chiamata.' : 'Autorizzato per questa sola chiamata.';
  }
  if (action === 'approve_thread') {
    if (isThing) return 'Confermata: in questa chat non te lo chiedo più per la stessa azione.';
    if (flow) {
      return `Invio verso ${describeDestination(flow.destination)} autorizzato per questa conversazione, per dati fino a questo livello (non dopo aver letto contenuto non attendibile).`;
    }
    const exit = combined ? ", con l'uscita di dati (non dopo aver letto contenuto non attendibile)" : '';
    return `Tool autorizzato per l'intera conversazione corrente${prefix ? ` (prefisso: "${prefix}")` : ''}${exit}.`;
  }
  if (isThing) return 'Confermata: non te lo chiedo più per la stessa azione.';
  if (commandPrefix?.startsWith('net:')) {
    return `Host ${commandPrefix.slice(4).trim()} aggiunto agli host ammessi (modificabili in Impostazioni > Sicurezza).`;
  }
  const exit = combined ? "; l'uscita di dati vale solo per questa conversazione" : '';
  return `Tool autorizzato permanentemente${prefix ? ` per "${prefix}"` : ''} (salvato nei permessi globali)${exit}.`;
}

/** Il prefisso per cui valgono "per questa chat" e "sempre": quello del server, o le prime due parole del comando. */
export function shownPrefix(commandPrefix?: string | null, command?: string | null): string | null {
  return commandPrefix || (command ? String(command).split(/\s+/).slice(0, 2).join(' ') : null);
}

/** Come si mostra una richiesta che il backend dice chiusa (o che è scaduta a schermo). */
export function outcomeOfClosed(closed: ClosedApproval): ApprovalOutcome {
  if (closed.code === 'expired') return 'expired';
  if (closed.code === 'already_resolved') return closed.action === 'denied' ? 'denied' : closed.action === 'approved' ? 'approved' : 'gone';
  return 'gone';
}
