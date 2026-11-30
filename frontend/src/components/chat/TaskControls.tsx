import React from 'react';
import { Pause, Play, XCircle } from 'lucide-react';
import type { TaskSummary } from '../../api/tasks';
import { isActiveTask } from '../../api/tasks';
import type { useTaskActions } from '../../hooks/useTaskActions';

interface TaskControlsProps {
  task: Pick<TaskSummary, 'task_id' | 'status' | 'cancel_requested'>;
  actions: ReturnType<typeof useTaskActions>;
}

const BUTTON =
  'inline-flex items-center gap-1 px-2 py-1 rounded-lg border border-border text-xs text-fg-muted hover:text-fg hover:bg-panel-hover transition cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed';

/** Pausa/Riprendi e Annulla di un task attivo, uguali nella scheda e nel pannello; l'errore dell'azione compare sotto. */
export const TaskControls: React.FC<TaskControlsProps> = ({ task, actions }) => {
  if (!isActiveTask(task.status)) return null;
  const { busy, error } = actions;
  // `input_required` aspetta la scheda di approvazione: pausa e ripresa non c'entrano, annullare sì
  const canPause = task.status === 'working' || task.status === 'submitted';
  return (
    <div className="stack-y-1">
      <div className="flex flex-wrap items-center gap-1.5">
        {canPause && (
          <button type="button" className={BUTTON} disabled={busy || task.cancel_requested} onClick={() => actions.pause(task.task_id)}>
            <Pause size={12} aria-hidden="true" /> Pausa
          </button>
        )}
        {task.status === 'paused' && (
          <button type="button" className={BUTTON} disabled={busy || task.cancel_requested} onClick={() => actions.resume(task.task_id)}>
            <Play size={12} aria-hidden="true" /> Riprendi
          </button>
        )}
        <button
          type="button"
          className={`${BUTTON} hover:text-rose-400`}
          disabled={busy || task.cancel_requested}
          onClick={() => actions.cancel(task.task_id)}
        >
          <XCircle size={12} aria-hidden="true" /> Annulla
        </button>
      </div>
      {error && (
        <p role="alert" className="text-xs text-rose-400">
          {error}
        </p>
      )}
    </div>
  );
};
