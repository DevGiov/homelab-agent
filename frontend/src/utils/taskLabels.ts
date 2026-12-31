import type { TaskEvent, TaskStatus } from '../api/tasks';

export type TaskTone = 'neutral' | 'active' | 'warning' | 'success' | 'danger';

/** Etichetta italiana e tono di ogni stato di un task; i valori restano quelli del backend. */
export const TASK_STATUS: Record<TaskStatus, { label: string; tone: TaskTone }> = {
  submitted: { label: 'In coda', tone: 'neutral' },
  working: { label: 'In corso', tone: 'active' },
  paused: { label: 'In pausa', tone: 'warning' },
  input_required: { label: 'Serve una conferma', tone: 'warning' },
  completed: { label: 'Fatto', tone: 'success' },
  failed: { label: 'Non riuscito', tone: 'danger' },
  canceled: { label: 'Annullato', tone: 'neutral' },
};

/** Classi del chip per tono, con i colori del tema per il contrasto. */
export const TONE_CLASSES: Record<TaskTone, string> = {
  neutral: 'bg-panel text-fg-muted border border-border',
  active: 'bg-accent/20 text-accent-text border border-accent/40',
  warning: 'bg-amber-500/20 text-amber-300 border border-amber-500/30',
  success: 'bg-emerald-500/20 text-emerald-300 border border-emerald-500/30',
  danger: 'bg-rose-500/20 text-rose-300 border border-rose-500/30',
};

/** Uno stato nuovo del backend compare così com'è. */
export const taskStatusInfo = (status: string) => TASK_STATUS[status as TaskStatus] ?? { label: status, tone: 'neutral' as TaskTone };

/** Data e ora brevi nel formato italiano; un testo che non è una data resta com'è. */
export const formatWhen = (iso: string) => {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString('it-IT', { dateStyle: 'short', timeStyle: 'short' });
};

/** Le modifiche annullabili non ancora annullate, per la conferma del ritorno indietro. */
export function pendingEffects(events: TaskEvent[]): string[] {
  const undone = new Set(events.filter((e) => e.type === 'revert' && e.data?.ok).map((e) => e.data?.effect));
  return events
    .filter((e) => e.type === 'effect' && e.data?.reversible && !undone.has(e.id))
    .map((e) => String(e.data?.summary ?? e.data?.tool ?? ''));
}

/** Modalità di sicurezza, scelta di delega e impegno stimato, come li dice la chat. */
export const SECURITY_LABELS: Record<string, string> = { safest: 'Safest', normal: 'Normal', auto: 'Auto', dangerous: 'Dangerous' };
export const DELEGATION_LABELS: Record<string, string> = { auto: 'Auto', always: 'Sempre', never: 'Mai' };
export const EFFORT_LABELS: Record<string, string> = { quick: 'breve', long: 'lungo' };
export const MODE_LABELS: Record<string, string> = { chat: 'Chat', ask: 'Domanda', act: 'Azione', plan: 'Piano' };

/** "850 ms", "4,2 s", "2 min 5 s": la durata di un passo, dai millisecondi misurati dal backend. */
export function formatMs(ms: number): string {
  if (!Number.isFinite(ms) || ms < 0) return '';
  if (ms < 1000) return `${Math.round(ms)} ms`;
  if (ms < 60000) return `${(ms / 1000).toLocaleString('it-IT', { maximumFractionDigits: 1 })} s`;
  const seconds = Math.round(ms / 1000);
  return seconds % 60 ? `${Math.floor(seconds / 60)} min ${seconds % 60} s` : `${seconds / 60} min`;
}

/** Durata in secondi interi, anche sotto il secondo ("0 s") e per un task ancora in corso (`to` = adesso). */
export function elapsedLabel(from?: string | null, to?: string | number | null): string | null {
  if (!from) return null;
  const end = to == null ? Date.now() : new Date(to).getTime();
  const seconds = Math.max(0, Math.round((end - new Date(from).getTime()) / 1000));
  if (!Number.isFinite(seconds)) return null;
  return formatMs(seconds * 1000).replace(/^(\d+) ms$/, '0 s');
}

/** L'ora (con i secondi) di un evento del task, nel formato italiano; un testo che non è una data resta com'è. */
export const formatClock = (iso: string) => {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleTimeString('it-IT', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
};

/** "1 immagine", "8 immagini": quante ne ha restituite il tool di un passo. */
export const imagesLabel = (count: number) => `${count} ${count === 1 ? 'immagine' : 'immagini'}`;
