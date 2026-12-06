import { useCallback, useState } from 'react';
import { addTaskNote, cancelTask, getTask, pauseTask, resumeTask, revertTask, type TaskSummary } from '../api/tasks';
import { formatApiError } from '../utils/error';
import { pendingEffects } from '../utils/taskLabels';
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
    /** Aggiunge una nota: `accepted` se il backend l'ha accettata, `notice` se non arriva all'esecutore e perché. */
    addNote: async (taskId: string, text: string): Promise<{ accepted: boolean; notice: string | null }> => {
      let notice = null as string | null;
      const accepted = await run(async () => {
        const result = await addTaskNote(taskId, text);
        notice = result.note_notice ?? null;
        return result;
      }, 'Nota non inviata');
      return { accepted, notice };
    },
    pause: (taskId: string) => run(() => pauseTask(taskId), 'Pausa non riuscita'),
    resume: (taskId: string) => run(() => resumeTask(taskId), 'Ripresa non riuscita'),
    /** Annulla le modifiche del task dopo la conferma; `true` se il backend ha accettato. */
    revert: async (
      taskId: string,
      count: number,
      summaries: string[] = [],
      external = false,
      remote: string | null = null,
      published = false
    ): Promise<boolean> => {
      if (external) {
        // Un lavoro esterno ha una sola modifica: il ramo che la CLI ha creato nel repository; se l'utente l'ha pubblicato, va via anche quello remoto
        const onRemote = published ? ` Il ramo è stato pubblicato: si elimina anche il ramo remoto${remote ? ` su ${remote}` : ''}.` : '';
        const message = `Elimino il ramo creato dal lavoro esterno?${onRemote} Il repository torna com'era prima; il lavoro svolto sul ramo si perde.`;
        if (!(await confirm({ message, confirmLabel: 'Elimina il ramo' }))) return false;
        return run(() => revertTask(taskId), 'Eliminazione del ramo non riuscita');
      }
      // La conferma vale come approvazione delle inverse (T3): dice quali modifiche si annullano. Chi non le ha già in mano (il
      // pannello Attività) le carica prima: il riepilogo non porta gli eventi del task (T-8)
      let known = summaries;
      if (known.length === 0) {
        try {
          known = pendingEffects((await getTask(taskId)).events);
        } catch {
          // Senza l'elenco la conferma dice solo quante sono
        }
      }
      const list = known.length ? `\n${known.slice(0, 8).map((s) => `- ${s}`).join('\n')}${known.length > 8 ? `\n… e altre ${known.length - 8}` : ''}\n` : ' ';
      const message = `Annullo le ${count} modifiche del task?${list}Quelle senza un'inversa restano: te le elenco.`;
      if (!(await confirm({ message, confirmLabel: 'Annulla le modifiche' }))) return false;
      return run(() => revertTask(taskId), 'Annullamento delle modifiche non riuscito');
    },
    cancel: async (taskId: string) => {
      const message = 'Annullare il task? Si ferma e non può essere ripreso; ciò che ha già fatto resta.';
      if (!(await confirm({ message, confirmLabel: 'Annulla il task' }))) return;
      await run(() => cancelTask(taskId), 'Annullamento non riuscito');
    },
  };
}
