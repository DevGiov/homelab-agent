import { useCallback, useState } from 'react';
import { cancelTask, pauseTask, resumeTask, type TaskSummary } from '../api/tasks';
import { formatApiError } from '../utils/error';
import type { Confirm } from './useConfirm';

/** Pausa, ripresa e annullamento di un task, condivisi dalla scheda e dal pannello. L'annullamento passa da `confirm`. */
export function useTaskActions(confirm: Confirm, onUpdated: (task: TaskSummary) => void) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const run = useCallback(
    async (action: () => Promise<TaskSummary>, failure: string) => {
      setBusy(true);
      setError(null);
      try {
        onUpdated(await action());
      } catch (err) {
        setError(formatApiError(err, failure));
      } finally {
        setBusy(false);
      }
    },
    [onUpdated]
  );

  return {
    busy,
    error,
    pause: (taskId: string) => run(() => pauseTask(taskId), 'Pausa non riuscita'),
    resume: (taskId: string) => run(() => resumeTask(taskId), 'Ripresa non riuscita'),
    cancel: async (taskId: string) => {
      const message = 'Annullare il task? Si ferma e non può essere ripreso; ciò che ha già fatto resta.';
      if (!(await confirm({ message, confirmLabel: 'Annulla il task' }))) return;
      await run(() => cancelTask(taskId), 'Annullamento non riuscito');
    },
  };
}
