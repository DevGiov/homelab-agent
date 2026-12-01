// Esecutore esterno (T5a): lo stato del runner, i repository e la creazione di un task esterno.
import { ApiError, http } from './http';
import type { ExecutorCli, ExecutorLimits } from './settings';
import type { TaskSummary } from './tasks';

/** Nomi per l'utente delle CLI (stessa costante del backend). */
export const CLI_NAMES: Record<ExecutorCli, string> = {
  claude: 'Claude Code',
  agy: 'agy (Gemini)',
  grok: 'Grok',
};

export const cliName = (cli: string | null | undefined): string => (cli ? (CLI_NAMES as Record<string, string>)[cli] ?? cli : '');

export interface ExecutorCliInfo {
  id: ExecutorCli;
  name: string;
  enabled: boolean;
  available: boolean;
  running: number;
  today: number;
}

export interface ExecutorsInfo {
  ready: boolean;
  clis: ExecutorCliInfo[];
  limits: Partial<ExecutorLimits>;
  runner: { reachable: boolean; error: string | null };
}

export interface ExecutorRepo {
  path: string;
  branch: string;
  kind: string;
}

export interface ExternalTaskRequest {
  thread_id: string | null;
  cli: string;
  repo: string;
  request: string;
  allow_exit?: boolean;
  /** Lo slug di un progetto (T4a): il task ne usa la cartella come contesto. */
  project?: string;
}

export const EXTERNAL_REQUEST_MAX = 8000;

export const getExecutors = (): Promise<ExecutorsInfo> => http.get('/executors');
export const getExecutorRepos = (): Promise<{ repos: ExecutorRepo[] }> => http.get('/executors/repos');
export const createExternalTask = (body: ExternalTaskRequest): Promise<TaskSummary> => http.post('/tasks/external', body);

/** Errori del 409/502 dell'esecutore esterno, in italiano; `null` se il codice non è noto. */
export const EXTERNAL_ERROR_MESSAGES: Record<string, string> = {
  executors_disabled: 'Gli agenti esterni non sono attivi: accendili e imposta il runner in Impostazioni, scheda Task.',
  cli_disabled: 'Questo agente è spento nelle impostazioni.',
  unknown_repo: 'Il repository non è tra quelli che il runner offre: aggiorna l\'elenco.',
  runner_unreachable: 'Il runner non risponde: controlla che sia acceso e raggiungibile.',
  daily_limit: 'Questo agente ha raggiunto il limite di lavori di oggi.',
  unknown_project: 'Il progetto non esiste più: aggiorna la pagina.',
};

/** Il codice dell'errore (`detail.code`) di una risposta del backend, se c'è. */
export function errorCode(err: unknown): string | null {
  if (!(err instanceof ApiError) || !err.detail || typeof err.detail !== 'object') return null;
  const code = (err.detail as { code?: unknown }).code;
  return typeof code === 'string' ? code : null;
}

/** `{message, can_override}` di un 409 `flow_denied`, altrimenti `null`. */
export function flowDenied(err: unknown): { message: string; canOverride: boolean } | null {
  if (!(err instanceof ApiError) || err.status !== 409 || errorCode(err) !== 'flow_denied') return null;
  const d = err.detail as { message?: unknown; can_override?: unknown };
  return { message: typeof d.message === 'string' && d.message ? d.message : err.message, canOverride: d.can_override === true };
}

export function externalErrorMessage(err: unknown): string {
  const code = errorCode(err);
  if (code && EXTERNAL_ERROR_MESSAGES[code]) return EXTERNAL_ERROR_MESSAGES[code];
  return err instanceof Error && err.message ? err.message : 'Lavoro non avviato';
}
