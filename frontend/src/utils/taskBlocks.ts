// Un blocco per richiesta in background (W18, ISS-65): i messaggi di un task (la scheda di presa in carico, le richieste di
// approvazione, il risultato) si mostrano insieme. È solo la vista: nessun messaggio si toglie dalla cronologia.
import type { FormattedMessage } from '../api/chat';
import { isActiveTask, type TaskApproval, type TaskSummary } from '../api/tasks';
import { approvalDecision, approvalRequest } from './approvalCard';

/** Un elemento della conversazione: un messaggio com'è, o il blocco di un task. */
export type ChatItem =
  | { kind: 'message'; message: FormattedMessage; index: number }
  | { kind: 'task'; block: TaskBlockData; index: number };

export interface TaskBlockData {
  taskId: string;
  /** Il messaggio di presa in carico ("Ci penso io"): ha la scheda del task. */
  card: FormattedMessage;
  /** Le richieste di approvazione del task, nell'ordine della conversazione. */
  approvals: FormattedMessage[];
  /** Il messaggio finale (il risultato, o l'errore o l'annullamento); l'ultimo, se per qualche motivo ce n'è più d'uno. */
  result: FormattedMessage | null;
  /** Gli altri messaggi del task che non sono né la scheda né un'approvazione né il risultato. */
  others: FormattedMessage[];
  summary: TaskSummary | null;
  /** Indice, nella conversazione, dell'ultimo dei messaggi del blocco. */
  lastIndex: number;
}

/** L'id del task a cui appartiene un messaggio dell'assistente (la scheda lo ha in `task`, gli altri in `task_id`). */
const taskIdOf = (m: FormattedMessage): string | null => (m.sender === 'assistant' ? m.task?.task_id ?? m.task_id ?? null : null);

/** Il messaggio porta la richiesta di approvazione di un tool, o il registro del task dice che la portava. */
function isApproval(m: FormattedMessage, summary: TaskSummary | undefined): boolean {
  return approvalRequest(m) !== null || Boolean(summary?.approvals?.some((a) => a.message_id === m.id));
}

/** L'esito registrato dal task per questo messaggio, o quello che il server scrive accanto alla richiesta; `null` se aspetta. */
export function approvalOutcome(m: FormattedMessage, summary: TaskSummary | null): TaskApproval['decision'] | 'gone' {
  const requestId = approvalRequest(m)?.requestId;
  const entry = summary?.approvals?.find((a) => a.message_id === m.id || a.request_id === requestId);
  const status = m.approval_state?.status;
  return entry?.decision ?? (status && status !== 'pending' ? status : null);
}

/** La richiesta aspetta ancora l'utente: nessuna decisione né dal task, né dal server, né da questa pagina, e il task non è finito. */
export function isPendingApproval(m: FormattedMessage, block: Pick<TaskBlockData, 'summary' | 'result'>): boolean {
  if (approvalDecision(m) || approvalOutcome(m, block.summary)) return false;
  if (block.summary) return isActiveTask(block.summary.status);
  return block.result === null;
}

/**
 * Raggruppa i messaggi dei task: il blocco sta dove sta il suo ultimo messaggio (la scheda, poi un'approvazione, poi il
 * risultato), così quello che arriva si vede in fondo come sempre. Un messaggio senza task resta com'è, e così quelli
 * dell'utente (le note per il task). Un task di cui manca la scheda di presa in carico non si raggruppa.
 */
export function groupTaskMessages(messages: FormattedMessage[], tasks: TaskSummary[] = []): ChatItem[] {
  const summaries = new Map(tasks.map((t) => [t.task_id, t]));
  const cards = new Map<string, FormattedMessage>();
  messages.forEach((m) => {
    if (m.sender === 'assistant' && m.task && !cards.has(m.task.task_id)) cards.set(m.task.task_id, m);
  });

  const blocks = new Map<string, TaskBlockData>();
  const inBlock = new Map<number, string>();
  messages.forEach((m, index) => {
    const taskId = taskIdOf(m);
    const card = taskId ? cards.get(taskId) : undefined;
    if (!taskId || !card) return;
    let block = blocks.get(taskId);
    if (!block) {
      block = { taskId, card, approvals: [], result: null, others: [], summary: summaries.get(taskId) ?? null, lastIndex: index };
      blocks.set(taskId, block);
    }
    inBlock.set(index, taskId);
    block.lastIndex = index;
    if (m === card) return;
    if (isApproval(m, summaries.get(taskId))) block.approvals.push(m);
    else {
      if (block.result) block.others.push(block.result);
      block.result = m;
    }
  });

  const items: ChatItem[] = [];
  messages.forEach((message, index) => {
    const taskId = inBlock.get(index);
    if (taskId === undefined) {
      items.push({ kind: 'message', message, index });
      return;
    }
    const block = blocks.get(taskId)!;
    if (block.lastIndex === index) items.push({ kind: 'task', block, index });
  });
  return items;
}

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

/** "27 s", "2 min 5 s", "1 h 5 min"; `null` se mancano i tempi o la durata non è positiva. */
export function formatDuration(startedAt?: string | null, finishedAt?: string | null): string | null {
  if (!startedAt || !finishedAt) return null;
  const seconds = Math.round((new Date(finishedAt).getTime() - new Date(startedAt).getTime()) / 1000);
  if (!Number.isFinite(seconds) || seconds <= 0) return null;
  if (seconds < 60) return `${seconds} s`;
  if (seconds < 3600) return seconds % 60 ? `${Math.floor(seconds / 60)} min ${seconds % 60} s` : `${seconds / 60} min`;
  const minutes = Math.floor((seconds % 3600) / 60);
  return minutes ? `${Math.floor(seconds / 3600)} h ${minutes} min` : `${seconds / 3600} h`;
}

/** La riga sopra il risultato: "In background · 3 passi · 27 s · 1 approvazione". Le parti a zero o ignote non ci sono. */
export function taskBlockLine(summary: TaskSummary | null, approvals: number): string {
  const parts = ['In background'];
  if (summary?.status === 'failed') parts.push('non riuscito');
  if (summary?.status === 'canceled') parts.push('annullato');
  if (summary && summary.steps_done > 0) parts.push(plural(summary.steps_done, 'passo', 'passi'));
  const duration = formatDuration(summary?.started_at, summary?.finished_at);
  if (duration) parts.push(duration);
  if (approvals > 0) parts.push(plural(approvals, 'approvazione', 'approvazioni'));
  return parts.join(' · ');
}

export const OUTCOME_LABELS: Record<string, string> = {
  approved: 'approvata',
  denied: 'rifiutata',
  expired: 'scaduta',
  canceled: 'annullata con il task',
  gone: 'chiusa',
};

/** Che cosa chiedeva l'approvazione: la domanda, o l'anteprima del comando, o il tool. */
export function approvalWhat(m: FormattedMessage): { text: string; question: boolean } {
  const request = approvalRequest(m);
  if (request?.question) return { text: request.question.replace(/\s*\?$/, ''), question: true };
  return { text: request?.commandPreview || (request && request.toolName !== 'tool' ? request.toolName : 'un tool'), question: false };
}
