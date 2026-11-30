import { useCallback, useState } from 'react';
import { addTaskNote, cancelTask, pauseTask, resumeTask, type TaskSummary } from '../api/tasks';
import { formatApiError } from '../utils/error';
import type { Confirm } from './useConfirm';

/** Pausa, ripresa e annullamento di un task, condivisi dalla scheda e dal pannello. L'annullamento passa da `confirm`. */
export function useTaskActions(confirm: Confirm, onUpdated: (task: TaskSummary) => void) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const run = useCallback(
    async (action: () => Promise<TaskSummary>, failure: string): Promise<boolean> => {
      setBusy(true);
      setError(null);
      try {
        onUpdated(await action());
        return true;
      } catch (err) {
        setError(formatApiError(err, failure));
        return false;
      } finally {
        setBusy(false);
      }
    },
    [onUpdated]
  );

  return {
    busy,
    error,
    /** Aggiunge una nota; `true` se il backend l'ha accettata. */
    addNote: (taskId: string, text: string) => run(() => addTaskNote(taskId, text), 'Nota non inviata'),
    pause: (taskId: string) => run(() => pauseTask(taskId), 'Pausa non riuscita'),
    resume: (taskId: string) => run(() => resumeTask(taskId), 'Ripresa non riuscita'),
    cancel: async (taskId: string) => {
      const message = 'Annullare il task? Si ferma e non può essere ripreso; ciò che ha già fatto resta.';
      if (!(await confirm({ message, confirmLabel: 'Annulla il task' }))) return;
      await run(() => cancelTask(taskId), 'Annullamento non riuscito');
    },
  };
}
