// Progetti (T4a): l'elenco, il progetto con le sue fasi, i file attraverso il runner. Contratto: docs/tasks/T4A_CONTRACT.md.
import { errorCode, flowDenied } from './executors';
import { ApiError, http } from './http';
import type { TaskSummary } from './tasks';
import { formatApiError } from '../utils/error';

export type ProjectPhase = 'draft' | 'research' | 'context' | 'plan' | 'approved' | 'running' | 'verify' | 'done';

/** Le fasi nell'ordine del contratto (punto 2). */
export const PROJECT_PHASES: readonly ProjectPhase[] = ['draft', 'research', 'context', 'plan', 'approved', 'running', 'verify', 'done'];

export const PHASE_LABELS: Record<ProjectPhase, string> = {
  draft: 'Bozza',
  research: 'Ricerca',
  context: 'Contesto',
  plan: 'Piano',
  approved: 'Approvato',
  running: 'In esecuzione',
  verify: 'Verifica',
  done: 'Fatto',
};

/**
 * La fase a cui porta "Fase precedente". "Approvato" non si può dare né da `PATCH` (`use_approve`) né da `/approve` (già
 * approvato): da "In esecuzione" si torna quindi a "Piano", dove si può approvare di nuovo.
 */
export function previousPhase(phase: ProjectPhase): ProjectPhase | null {
  const i = PROJECT_PHASES.indexOf(phase);
  if (i <= 0) return null;
  return phase === 'running' ? 'plan' : PROJECT_PHASES[i - 1];
}

export function nextPhase(phase: ProjectPhase): ProjectPhase | null {
  const i = PROJECT_PHASES.indexOf(phase);
  return i < 0 || i === PROJECT_PHASES.length - 1 ? null : PROJECT_PHASES[i + 1];
}

export const phaseLabel = (phase: string): string => (PHASE_LABELS as Record<string, string>)[phase] ?? phase;

export interface ProjectSummary {
  slug: string;
  title: string;
  phase: ProjectPhase;
  code_repo: string | null;
  code_branch: string | null;
  created_at: string;
  updated_at: string;
  tasks: { total: number; active: number };
}

export interface ProjectsList {
  available: boolean;
  reason: string | null;
  /** Il repository dei progetti del runner (`projects_repo`), null se non disponibile. */
  repo: string | null;
  projects: ProjectSummary[];
}

export interface ProjectFile {
  path: string;
  size: number;
  etag: string;
}

/** Evento del progetto: `phase` ha `{from, to, by}`, `file` `{path, commit, by}`, `linked` `{code_repo, code_branch}`. */
export interface ProjectEvent {
  id?: number;
  slug?: string;
  ts: string;
  type: string;
  data: Record<string, any>;
}

export interface ProjectDetail extends Omit<ProjectSummary, 'tasks'> {
  /** `null` quando il runner non risponde: il motivo sta in `files_error`. */
  files: ProjectFile[] | null;
  files_error: string | null;
  tasks: TaskSummary[];
  events: ProjectEvent[];
}

export interface ProjectFileContent {
  path: string;
  content: string;
  size: number;
  etag: string;
}

/** Esito di una scrittura: `pushed: false` vuol dire commit fatto ma push non riuscito (`push_error` dice perché). */
export interface ProjectFileSaved {
  path: string;
  etag: string;
  commit: string | null;
  created: boolean;
  pushed: boolean;
  push_error?: string | null;
}

export interface NewProject {
  title: string;
  slug?: string;
  goal: string;
  code_repo?: string | null;
  code_branch?: string | null;
  allow_exit?: boolean;
}

export interface ProjectPatch {
  title?: string;
  phase?: ProjectPhase;
  code_repo?: string | null;
  code_branch?: string | null;
}

export const SLUG_PATTERN = /^[a-z0-9][a-z0-9-]{1,62}$/;
export const SLUG_MAX_PROPOSED = 40;
export const TITLE_MAX = 200;
export const GOAL_MAX = 20000;

const projectPath = (slug: string) => `/projects/${encodeURIComponent(slug)}`;
const filePath = (slug: string, path: string) => `${projectPath(slug)}/files/${path.split('/').map(encodeURIComponent).join('/')}`;

export const listProjects = (): Promise<ProjectsList> => http.get('/projects');
export const createProject = (body: NewProject): Promise<ProjectSummary> => http.post('/projects', body);
export const getProject = (slug: string): Promise<ProjectDetail> => http.get(projectPath(slug));
export const patchProject = (slug: string, body: ProjectPatch): Promise<ProjectSummary> => http.patch(projectPath(slug), body);
export const approveProject = (slug: string): Promise<ProjectSummary> => http.post(`${projectPath(slug)}/approve`);
export const getProjectFile = (slug: string, path: string): Promise<ProjectFileContent> => http.get(filePath(slug, path));

/** `etag` dato: la scrittura fallisce con 409 se il file è cambiato; `null`: il file non deve esistere ancora. */
export const putProjectFile = (
  slug: string,
  path: string,
  body: { content: string; etag?: string | null; allow_exit?: boolean },
): Promise<ProjectFileSaved> => http.put(filePath(slug, path), body);

/** Messaggi in italiano per i codici d'errore (`detail.code`) dei progetti, del runner e del controllo delle uscite. */
export const PROJECT_ERROR_MESSAGES: Record<string, string> = {
  commit_failed: 'Il runner non è riuscito a salvare il commit: riprova, e se si ripete controlla il repository dei progetti.',
  projects_unavailable: 'I progetti non sono disponibili: controlla gli agenti esterni e il repository dei progetti del runner in Impostazioni › Task.',
  projects_disabled: 'Il runner non ha un repository dei progetti: configuralo sulla macchina del runner.',
  runner_unreachable: 'Il runner non risponde: controlla che sia acceso e raggiungibile.',
  project_exists: 'Esiste già un progetto con questo nome breve: scegline un altro.',
  project_not_found: 'Il progetto non esiste.',
  file_not_found: 'Il file non esiste.',
  unknown_repo: "Il repository non è tra quelli che il runner offre: aggiorna l'elenco.",
  conflict: 'Il file è cambiato nel frattempo: ricarica',
  bad_slug: 'Il nome breve non è valido: usa minuscole, cifre e trattini.',
  bad_path: 'Il percorso non è valido: usa cartelle e nomi semplici, con un\'estensione ammessa.',
  too_large: 'Il file è troppo grande.',
  bad_content: 'Il contenuto non è testo valido: niente byte nulli, solo UTF-8.',
  use_approve: 'La fase "Approvato" si dà solo con "Approva il piano".',
  already_approved: 'Il piano è già approvato.',
  projects_wrong_branch: 'Il repository dei progetti non è sul ramo atteso: va sistemato sulla macchina del runner.',
  projects_diverged: 'Il ramo dei progetti non è allineato al remoto: va sistemato a mano sulla macchina del runner.',
};

/** Il messaggio italiano di un errore dei progetti; `flow_denied` porta il suo testo, il resto ricade sul messaggio del backend. */
export function projectErrorMessage(err: unknown, fallback = 'Operazione non riuscita'): string {
  const denied = flowDenied(err);
  if (denied) return denied.message;
  const code = errorCode(err);
  if (code && PROJECT_ERROR_MESSAGES[code]) return PROJECT_ERROR_MESSAGES[code];
  if (err instanceof ApiError && err.status === 404) return PROJECT_ERROR_MESSAGES.project_not_found;
  return formatApiError(err, fallback);
}

/** Lo slug proposto da un titolo: minuscole, accenti tolti, il resto diventa `-`, al massimo 40 caratteri (come il backend). */
export function slugFromTitle(title: string): string {
  const slug = title
    .normalize('NFD')
    .replace(/[̀-ͯ]/g, '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '');
  return slug.slice(0, SLUG_MAX_PROPOSED).replace(/-+$/, '');
}

export const PATH_EXTENSIONS = ['.md', '.txt', '.json', '.yaml', '.yml', '.toml', '.csv'] as const;
const SEGMENT_PATTERN = /^[A-Za-z0-9_][A-Za-z0-9._-]{0,99}$/;
const MAX_SEGMENTS = 6;

/** Il motivo per cui un percorso di file non rispetta il contratto (punto 1.2), oppure `null` se va bene. */
export function validateFilePath(path: string): string | null {
  if (!path) return 'Scrivi il percorso del file.';
  const segments = path.split('/');
  if (segments.length > MAX_SEGMENTS) return `Il percorso può avere al massimo ${MAX_SEGMENTS} cartelle e nomi.`;
  if (segments.some((s) => s === '')) return 'Il percorso non può cominciare o finire con "/" né avere "//".';
  if (segments.some((s) => s === '..' || s === '.')) return 'Il percorso non può contenere "." o "..".';
  if (segments.some((s) => s.startsWith('.'))) return 'Niente file o cartelle nascosti: i nomi non cominciano con un punto.';
  const bad = segments.find((s) => !SEGMENT_PATTERN.test(s));
  if (bad !== undefined) return `"${bad}" non è un nome valido: lettere, cifre, "_", "." e "-", al massimo 100 caratteri.`;
  const last = segments[segments.length - 1];
  if (last.toLowerCase() === 'agents.md') return 'AGENTS.md non si scrive da qui.';
  if (!PATH_EXTENSIONS.some((ext) => last.endsWith(ext))) return `L'estensione deve essere una di: ${PATH_EXTENSIONS.join(' ')}.`;
  return null;
}

/** Esegue `run(false)`; se il controllo delle uscite chiede conferma (`flow_denied` con `can_override`) ripete con `allow_exit` dopo il sì. */
export async function withExitConfirm<T>(
  run: (allowExit: boolean) => Promise<T>,
  ask: (message: string) => Promise<boolean>,
): Promise<T | null> {
  try {
    return await run(false);
  } catch (err) {
    const denied = flowDenied(err);
    if (!denied?.canOverride) throw err;
    return (await ask(denied.message)) ? run(true) : null;
  }
}
