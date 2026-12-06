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
