import { apiUrl, ApiError, authHeaders, errorFromResponse, http } from './http';
import { readSseEvents } from './sse';

export type TaskStatus = 'submitted' | 'working' | 'paused' | 'input_required' | 'completed' | 'failed' | 'canceled';

export interface TaskSummary {
  task_id: string;
  thread_id: string;
  request: string;
  mode: string;
  status: TaskStatus;
  status_reason?: string | null;
  cancel_requested?: boolean;
  provider?: string | null;
  created_at: string;
  started_at?: string | null;
  finished_at?: string | null;
  steps_done: number;
  /** Il `summary` dell'ultimo passo iniziato e non chiuso. */
  current_step?: string | null;
  /** Quando il task è stato annullato con "Annulla quello che ha fatto". */
  /** Quando il ritorno indietro è partito; `revert_done` dice quando è finito. */
  revert_done?: boolean;
  reverted_at?: string | null;
  /** Modifiche registrate dal task e quante hanno un'inversa. */
  effects?: { total: number; reversible: number };
  /** Task eseguito da una CLI esterna (T5a); `null` per i task del nostro ciclo. */
  executor?: 'claude' | 'agy' | 'grok' | null;
  repo?: string | null;
  external?: ExternalResult | null;
  /** Lo slug del progetto a cui il task appartiene (T4a), se ce n'è uno. */
  project?: string | null;
}

/** Il job sul runner: i campi del risultato sono `null` finché il job non è finito. */
export interface ExternalResult {
  job_id: string;
  branch: string | null;
  diff_stat: string | null;
  changed_paths: string[] | null;
  commit: string | null;
  tests: { command: string[]; exit_code: number | null; timed_out: boolean } | null;
  seconds: number | null;
  branch_deleted: boolean | null;
}

/** Evento salvato di un task (`step`, `status`, `approval`, `note`); `data` dipende dal tipo. */
export interface TaskEvent {
  id?: number;
  task_id?: string;
  ts: string;
  type: string;
  data: Record<string, any>;
}

export interface TaskDetails extends TaskSummary {
  events: TaskEvent[];
}

/** Il task dentro la risposta immediata di un turno (`final` e cronologia). */
export interface TaskRef {
  task_id: string;
  status: TaskStatus;
  request: string;
}

/** Evento dello stream di un task, già decodificato. */
export interface TaskStreamEvent {
  type: 'sync' | 'step' | 'content' | 'reasoning' | 'status' | 'final' | 'task' | string;
  [key: string]: any;
}

const ACTIVE: ReadonlySet<string> = new Set<TaskStatus>(['submitted', 'working', 'paused', 'input_required']);

export const isActiveTask = (status: TaskStatus) => ACTIVE.has(status);

const taskPath = (taskId: string) => `/tasks/${encodeURIComponent(taskId)}`;

export function listTasks(params: { status?: 'active' | 'all'; threadId?: string } = {}): Promise<TaskSummary[]> {
  return http.get('/tasks', { status: params.status ?? 'active', thread_id: params.threadId });
}

export function getTask(taskId: string): Promise<TaskDetails> {
  return http.get(taskPath(taskId));
}

/** Segue lo stream SSE del task; la promise si chiude quando lo stream finisce o `signal` lo interrompe. */
export async function streamTask(taskId: string, onEvent: (event: TaskStreamEvent) => void, signal?: AbortSignal): Promise<void> {
  try {
    const response = await fetch(apiUrl(`${taskPath(taskId)}/stream`), { headers: authHeaders(), signal });
    if (!response.ok) throw await errorFromResponse(response);
    if (!response.body) throw new Error('ReadableStream non supportato da questo browser.');
    for await (const event of readSseEvents(response.body)) onEvent(event);
  } catch (err) {
    if (!(err instanceof DOMException && err.name === 'AbortError')) throw err;
  }
}

/** Messaggi leggibili dei 409 del backend (`detail.code`). */
const CONFLICT_MESSAGES: Record<string, string> = {
  task_finished: 'Il task è già finito.',
  not_paused: 'Il task non è in pausa.',
};

/** Una nota a un task finito non si applica più: il messaggio dice cosa fare. */
const NOTE_CONFLICT_MESSAGES: Record<string, string> = {
  task_finished: 'Il task è già finito: scrivi un messaggio nuovo.',
};

async function send(path: string, body: unknown, messages: Record<string, string>): Promise<TaskSummary> {
  try {
    return await http.post<TaskSummary>(path, body);
  } catch (err) {
    const code = err instanceof ApiError && err.status === 409 ? (err.detail as { code?: string } | null)?.code : undefined;
    if (code && messages[code]) throw new ApiError(409, err instanceof ApiError ? err.detail : null, messages[code]);
    throw err;
  }
}

/** Il 409 dell'annullamento: il messaggio dice perché non si può. */
const REVERT_CONFLICT_MESSAGES: Record<string, string> = {
  task_active: 'Il task è ancora in corso: fermalo prima di annullare le modifiche.',
  already_reverted: 'Le modifiche di questo task sono già state annullate.',
  nothing_to_revert: 'Il task non ha modifiche che si possano annullare.',
};

const command = (taskId: string, action: 'pause' | 'resume' | 'cancel') => send(`${taskPath(taskId)}/${action}`, undefined, CONFLICT_MESSAGES);

export const pauseTask = (taskId: string) => command(taskId, 'pause');
export const resumeTask = (taskId: string) => command(taskId, 'resume');
export const cancelTask = (taskId: string) => command(taskId, 'cancel');

export const NOTE_MAX_LENGTH = 2000;

/** Aggiunge una nota a un task attivo; il backend la legge prima del passo successivo. */
export const addTaskNote = (taskId: string, text: string) => send(`${taskPath(taskId)}/notes`, { text }, NOTE_CONFLICT_MESSAGES);

/** Annulla le modifiche reversibili di un task finito; 202, il lavoro prosegue nel backend e si segue con gli eventi `revert`. */
export const revertTask = (taskId: string) => send(`${taskPath(taskId)}/revert`, undefined, REVERT_CONFLICT_MESSAGES);
