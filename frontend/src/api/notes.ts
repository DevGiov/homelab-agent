// Gli appunti (docs/tasks/T7_3_CONTRACT.md, punti 1 e 5): qualcosa su cui tornare, senza scadenza. Da più appunti sullo
// stesso tema può nascere un progetto, scelti a mano o proposti nella pagina Proposte.
import { errorCode, http } from './http';
import { projectErrorMessage, type ProjectSummary } from './projects';
import type { SensitivityLabel } from '../utils/sensitivity';

export type NoteStatus = 'open' | 'used' | 'archived';

export interface Note {
  id: string;
  text: string;
  /** `web`, `chat`, `telegram`, `device`, `proposal`; il backend può aggiungerne. */
  origin: string;
  origin_thread?: string | null;
  /** Il nome del dispositivo. */
  origin_name?: string | null;
  label?: SensitivityLabel;
  untrusted?: boolean;
  status: NoteStatus;
  project_slug: string | null;
  created_at: string;
  updated_at: string;
}

export interface NotePage {
  notes: Note[];
  total: number;
}

export const NOTE_MAX = 2000;

const path = (id: string) => `/notes/${encodeURIComponent(id)}`;

export function listNotes(params: { status: NoteStatus; query?: string; limit: number; offset?: number }): Promise<NotePage> {
  return http.get('/notes', { ...params, query: params.query || undefined });
}

/** `created: false`: tra gli aperti c'era già lo stesso testo, e torna quello. */
export function createNote(text: string): Promise<{ note: Note; created: boolean }> {
  return http.post('/notes', { text });
}

export function changeNote(id: string, changes: { text?: string; status?: 'open' | 'archived' }): Promise<Note> {
  return http.patch(path(id), changes);
}

export function deleteNote(id: string): Promise<void> {
  return http.delete(path(id));
}

export interface ProjectFromNotes {
  note_ids: string[];
  title: string;
  goal?: string;
  allow_exit?: boolean;
}

export function createProjectFromNotes(body: ProjectFromNotes): Promise<{ project: ProjectSummary }> {
  return http.post('/notes/project', body);
}

/** Cerca adesso progetti negli appunti: quello che trova arriva tra le proposte. */
export function suggestProjects(): Promise<{ started: boolean; reason?: 'running' | 'too_few' | string }> {
  return http.post('/notes/suggest');
}

const NOTE_ERROR_MESSAGES: Record<string, string> = {
  note_used: 'Un appunto è già in un progetto: aggiorno l\'elenco.',
  note_not_found: 'Un appunto non c\'è più: aggiorno l\'elenco.',
  project_exists: 'Esiste già un progetto con un nome simile: cambia il titolo.',
};

/** Il codice dice che l'elenco a schermo non è più quello del server. */
export const isStaleNote = (err: unknown): boolean => ['note_used', 'note_not_found'].includes(errorCode(err) ?? '');

/** Il messaggio italiano di un errore sugli appunti; il resto come per i progetti (uscita negata, runner) o dal backend. */
export function noteErrorMessage(err: unknown, fallback = 'Operazione non riuscita'): string {
  const code = errorCode(err);
  if (code && NOTE_ERROR_MESSAGES[code]) return NOTE_ERROR_MESSAGES[code];
  return projectErrorMessage(err, fallback);
}
