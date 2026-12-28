// Esecutore esterno (T5a): lo stato del runner, i repository e la creazione di un task esterno.
import { ApiError, errorCode, http } from './http';
import type { ExecutorLimits } from './settings';
import type { TaskSummary } from './tasks';

/** Una CLI del runner: l'elenco è configurazione, nel codice non c'è nessun nome. */
export interface ExecutorCliInfo {
  id: string;
  name: string;
  enabled: boolean;
  available: boolean;
  running: number;
  today: number;
  /** La CLI può eseguire comandi (gira nell'area protetta). */
  commands: boolean;
  /** Il modello è in casa. */
  local: boolean;
  resume: boolean;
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

/** Un ramo `wip/` o `agent/` del remoto, con la distanza dal ramo principale. */
export interface ExecutorBranch {
  name: string;
  sha: string;
  date: string;
  subject: string;
  ahead: number;
  behind: number;
}

export interface ExecutorBranches {
  repo: string;
  default: string;
  /** `false`: il remoto non ha risposto e l'elenco è quello di prima (`fetch_error` dice perché). */
  fetched: boolean;
  fetch_error: string | null;
  branches: ExecutorBranch[];
}

/** Un modello per le CLI con il modello in casa. */
export interface ExecutorModel {
  name: string;
  /** La finestra di contesto, in token. */
  context: number;
  loaded: boolean;
  configured: boolean;
}

export interface ExecutorModels {
  models: ExecutorModel[];
  /** Quello di un lavoro che non ne chiede uno, adesso. */
  default: string | null;
  /** Il modello grande caricato sul server: chiederne un altro lo scarica. */
  in_use: string | null;
  /** Perché l'elenco non si può sapere. */
  reason: string | null;
}

export interface ExternalTaskRequest {
  thread_id: string | null;
  cli: string;
  repo: string;
  request: string;
  allow_exit?: boolean;
  /** Lo slug di un progetto (T4a): il task ne usa la cartella come contesto. */
  project?: string;
  /** Il ramo da cui partire; senza, quello dichiarato del repository. */
  base_ref?: string;
  /** L'autorizzazione a pubblicare il ramo alla fine. */
  publish?: boolean;
  /** Il modello, solo per una CLI con il modello in casa; senza, lo sceglie il runner. */
  model?: string;
  /** Conferma di un secondo lavoro sullo stesso ramo o progetto. */
  allow_double?: boolean;
  /** Le modalità della conversazione da cui parte: il backend le salva con il lavoro. */
  isolated?: boolean;
  clean?: boolean;
}

export const EXTERNAL_REQUEST_MAX = 8000;

export const getExecutors = (): Promise<ExecutorsInfo> => http.get('/executors');
export const getExecutorRepos = (): Promise<{ repos: ExecutorRepo[] }> => http.get('/executors/repos');
export const getExecutorBranches = (repo: string): Promise<ExecutorBranches> => http.get('/executors/branches', { repo });
export const getExecutorModels = (): Promise<ExecutorModels> => http.get('/executors/models');
export const createExternalTask = (body: ExternalTaskRequest): Promise<TaskSummary> => http.post('/tasks/external', body);

/** Errori del 409/502 dell'esecutore esterno, in italiano; `null` se il codice non è noto. */
export const EXTERNAL_ERROR_MESSAGES: Record<string, string> = {
  executors_disabled: 'Gli agenti esterni non sono attivi: accendili e imposta il runner in Impostazioni, scheda Task.',
  cli_disabled: 'Questo agente è spento nelle impostazioni.',
  unknown_repo: 'Il repository non è tra quelli che il runner offre: aggiorna l\'elenco.',
  runner_unreachable: 'Il runner non risponde: controlla che sia acceso e raggiungibile.',
  daily_limit: 'Questo agente ha raggiunto il limite di lavori di oggi.',
  unknown_project: 'Il progetto non esiste più: aggiorna la pagina.',
  project_not_found: 'Il progetto non esiste più: aggiorna la pagina.',
  bad_base_ref: 'Il ramo di partenza non si trova: scegline un altro.',
  offline_unsupported: 'Questo lavoro va fatto senza rete, e questo agente non lo sa fare: scegline un altro.',
  model_unsupported: 'Questo agente usa il suo modello: non se ne sceglie un altro.',
  bad_model: 'Il modello non è un nome valido: scegline un altro.',
  already_working: 'Un agente sta già lavorando su questo ramo o su questo progetto.',
  no_code_repo: 'Il progetto non ha un repository di codice: collegalo nella pagina del progetto.',
};

/** Il controllo vicino a cui mostrare un errore dell'avvio. */
export type StartField = 'cli' | 'repo' | 'base' | 'model' | 'form';

const ERROR_FIELDS: Record<string, StartField> = {
  bad_base_ref: 'base',
  unknown_repo: 'repo',
  cli_disabled: 'cli',
  daily_limit: 'cli',
  offline_unsupported: 'cli',
  model_unsupported: 'model',
  bad_model: 'model',
};

export const startErrorField = (err: unknown): StartField => ERROR_FIELDS[errorCode(err) ?? ''] ?? 'form';

/** `{message, can_override}` di un 409 `flow_denied`, altrimenti `null`. */
export function flowDenied(err: unknown): { message: string; canOverride: boolean } | null {
  if (!(err instanceof ApiError) || err.status !== 409 || errorCode(err) !== 'flow_denied') return null;
  const d = err.detail as { message?: unknown; can_override?: unknown };
  return { message: typeof d.message === 'string' && d.message ? d.message : err.message, canOverride: d.can_override === true };
}

/** I due rifiuti che l'utente può superare, con il suo sì. */
export interface StartFlags {
  allow_exit?: boolean;
  allow_double?: boolean;
}

export interface StartQuestion {
  title?: string;
  message: string;
  confirmLabel: string;
}

/**
 * Avvia un lavoro: se il controllo delle uscite o il doppio lavoro chiedono conferma, la domanda passa a `ask` e la
 * richiesta si ripete con il permesso. `null` se l'utente dice di no.
 */
export async function startWithConfirms<T>(run: (flags: StartFlags) => Promise<T>, ask: (question: StartQuestion) => Promise<boolean>): Promise<T | null> {
  const flags: StartFlags = {};
  for (;;) {
    try {
      return await run({ ...flags });
    } catch (err) {
      const denied = flowDenied(err);
      const double = errorCode(err) === 'already_working' && (err as ApiError & { detail: { can_override?: unknown } }).detail.can_override === true;
      if (denied?.canOverride && !flags.allow_exit) {
        if (!(await ask({ message: denied.message, confirmLabel: 'Invia lo stesso' }))) return null;
        flags.allow_exit = true;
      } else if (double && !flags.allow_double) {
        const message = `${EXTERNAL_ERROR_MESSAGES.already_working} I due lavori non si vedono fra loro. Ne avvio un altro?`;
        if (!(await ask({ title: 'C\'è già un lavoro in corso', message, confirmLabel: 'Avvia lo stesso' }))) return null;
        flags.allow_double = true;
      } else {
        throw err;
      }
    }
  }
}

export function externalErrorMessage(err: unknown): string {
  const code = errorCode(err);
  if (code && EXTERNAL_ERROR_MESSAGES[code]) return EXTERNAL_ERROR_MESSAGES[code];
  return err instanceof Error && err.message ? err.message : 'Lavoro non avviato';
}
