import { apiUrl, ApiError, errorFromResponse, fetchWithKey, http } from './http';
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
  /** Le richieste di approvazione del task, con il messaggio che le porta nella conversazione e l'esito (W18). */
  approvals?: TaskApproval[];
  /** Task eseguito da una CLI esterna (T5a); `null` per i task del nostro ciclo. */
  executor?: string | null;
  repo?: string | null;
  /** Il ramo da cui è partito un lavoro esterno, se non quello dichiarato. */
  base_ref?: string | null;
  /** Il modello chiesto per un lavoro esterno; vuoto se lo sceglie il runner. */
  model?: string | null;
  /** Il ramo si pubblica da solo alla fine. */
  publish?: boolean;
  external?: ExternalResult | null;
  /** Lo slug del progetto a cui il task appartiene (T4a), se ce n'è uno. */
  project?: string | null;
  /** L'id del lavoro del piano a cui il task appartiene (T4b), se ce n'è uno. */
  project_item?: string | null;
}

/** Una richiesta di approvazione del task: `decision` è None finché aspetta. */
export interface TaskApproval {
  request_id: string;
  message_id: string;
  decision: 'approved' | 'denied' | 'expired' | 'canceled' | null;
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
  /** Il modello usato, per una CLI con il modello in casa. */
  model?: string | null;
  branch_deleted: boolean | null;
  /** Il ramo è stato pubblicato sul remoto (T5b): indirizzo senza credenziali, link al confronto (GitHub) e quando. */
  published?: PublishedBranch | null;
}

export interface PublishedBranch {
  remote: string | null;
  compare_url: string | null;
  at: string | null;
}

/** Evento salvato di un task (`step`, `status`, `approval`, `note`); `data` dipende dal tipo. */
export interface TaskEvent {
  id?: number;
  task_id?: string;
  ts: string;
  type: string;
  data: Record<string, any>;
}

/** Con che argomenti il task è partito (W17); un campo che il task non ha manca. */
export interface TaskRequestInfo {
  model?: string;
  security_mode?: string;
  /** La scelta dell'utente per la delega: auto, always, never. */
  delegation?: string;
  web_search?: string | boolean;
  /** La decisione del router: modalità, ricerca web e impegno stimato (`quick` o `long`). */
  route_decision?: { mode?: string; web_search_needed?: boolean; effort?: string };
}

export interface TaskDetails extends TaskSummary {
  events: TaskEvent[];
  /** Solo nel dettaglio (`GET /v1/tasks/{id}`), non nell'elenco. */
  request_info?: TaskRequestInfo;
  /** Il messaggio con il risultato, a task finito. */
  result_message_id?: string | null;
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
    const response = await fetchWithKey(apiUrl(`${taskPath(taskId)}/stream`), { signal });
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
  not_working: 'Il task non sta lavorando: la pausa vale solo mentre lavora.',
  not_pausable: 'Questo task gira su un agente esterno: non si mette in pausa, si può solo annullare.',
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
export const addTaskNote = (taskId: string, text: string): Promise<NoteResult> =>
  send(`${taskPath(taskId)}/notes`, { text }, NOTE_CONFLICT_MESSAGES) as Promise<NoteResult>;

/** La risposta di una nota: il `TaskSummary`, più `note_notice` quando la nota è salvata ma non arriva all'esecutore (livello dei dati, runner che non risponde). */
export type NoteResult = TaskSummary & { note_notice?: string | null };

/** Annulla le modifiche reversibili di un task finito; 202, il lavoro prosegue nel backend e si segue con gli eventi `revert`. */
export const revertTask = (taskId: string) => send(`${taskPath(taskId)}/revert`, undefined, REVERT_CONFLICT_MESSAGES);

/** Messaggi italiani degli errori della pubblicazione (`detail.code`, qualunque sia lo status). */
const PUBLISH_ERROR_MESSAGES: Record<string, string> = {
  not_external: 'Questo task non è un lavoro di un agente esterno.',
  nothing_to_publish: 'Il lavoro non ha fatto nessun commit: non c\'è niente da pubblicare.',
  branch_deleted: 'Il ramo è stato eliminato: non si può più pubblicare.',
  branch_not_found: 'Il ramo non esiste più nel repository: non si può pubblicare.',
  job_running: 'Il lavoro non è ancora finito.',
  no_remote: 'Il repository non ha un remoto origin: aggiungilo e riprova.',
  publish_rejected: 'Il remoto ha rifiutato il ramo, per esempio perché ne ha già uno con lo stesso nome e un\'altra storia. Non l\'ho forzato.',
  publish_failed: 'Il push non è riuscito (rete o tempo scaduto): riprova fra poco.',
  runner_unreachable: 'Il runner non risponde: controlla che sia acceso e raggiungibile.',
  executors_disabled: 'Gli agenti esterni non sono attivi: accendili e imposta il runner in Impostazioni, scheda Task.',
};
/** Per questi il motivo del remoto (già senza credenziali) aiuta: si aggiunge dopo il messaggio. */
const PUBLISH_REASON_CODES = new Set(['publish_rejected', 'publish_failed']);
const REASON_MAX = 200;

/** Pubblica il ramo del lavoro esterno sul remoto del repository (T5b); solo l'utente lo fa, non c'è un tool. */
export async function publishTask(taskId: string): Promise<TaskSummary> {
  try {
    return await http.post<TaskSummary>(`${taskPath(taskId)}/publish`, undefined);
  } catch (err) {
    if (!(err instanceof ApiError) || !err.detail || typeof err.detail !== 'object') throw err;
    const { code, message } = err.detail as { code?: unknown; message?: unknown };
    const text = typeof code === 'string' ? PUBLISH_ERROR_MESSAGES[code] : undefined;
    if (!text) throw err;
    const reason = typeof code === 'string' && PUBLISH_REASON_CODES.has(code) && typeof message === 'string' && message ? ` (${message.slice(0, REASON_MAX)})` : '';
    throw new ApiError(err.status, err.detail, `${text}${reason}`);
  }
}
