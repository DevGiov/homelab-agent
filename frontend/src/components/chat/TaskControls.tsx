import React from 'react';
import { Pause, Play, Undo2, XCircle } from 'lucide-react';
import type { TaskSummary } from '../../api/tasks';
import { isActiveTask } from '../../api/tasks';
import type { useTaskActions } from '../../hooks/useTaskActions';

interface TaskControlsProps {
  task: Pick<TaskSummary, 'task_id' | 'status' | 'executor' | 'cancel_requested' | 'reverted_at' | 'revert_done' | 'effects'>;
  /** Le modifiche ancora annullabili, per la conferma. */
  effectSummaries?: string[];
  /** Il task è già in annullamento: il pulsante resta spento. */
  reverting?: boolean;
  /** L'annullamento è stato accettato dal backend. */
  onReverting?: () => void;
  actions: ReturnType<typeof useTaskActions>;
}

const BUTTON =
  'inline-flex items-center gap-1 px-2 py-1 rounded-lg border border-border text-xs text-fg-muted hover:text-fg hover:bg-panel-hover transition cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed';

const formatWhen = (iso: string) => {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString('it-IT', { dateStyle: 'short', timeStyle: 'short' });
};

/** "Annulla quello che ha fatto" per un task finito, oppure la data dell'annullamento già fatto. */
const RevertControl: React.FC<TaskControlsProps> = ({ task, actions, reverting, onReverting, effectSummaries }) => {
  const reversible = task.effects?.reversible ?? 0;
  if (task.reverted_at && !task.revert_done) return <p className="text-xs text-fg-muted">Annullamento delle modifiche in corso…</p>;
  if (task.reverted_at) {
    const what = task.executor ? 'Ramo eliminato il' : 'Annullate il';
    return <p className="text-xs text-fg-muted">{what} {formatWhen(task.reverted_at)}</p>;
  }
  if (reversible === 0) return null;
  return (
    <div className="stack-y-1">
      <div className="flex flex-wrap items-center gap-1.5">
        <button
          type="button"
          className={BUTTON}
          disabled={actions.busy || reverting}
          onClick={async () => {
            if (await actions.revert(task.task_id, reversible, effectSummaries, !!task.executor)) onReverting?.();
          }}
        >
          <Undo2 size={12} aria-hidden="true" /> {task.executor ? 'Elimina il ramo' : 'Annulla quello che ha fatto'}
        </button>
      </div>
      {actions.error && (
        <p role="alert" className="text-xs text-rose-400">
          {actions.error}
        </p>
      )}
    </div>
  );
};

/** Pausa/Riprendi e Annulla di un task attivo, uguali nella scheda e nel pannello; l'errore dell'azione compare sotto. */
export const TaskControls: React.FC<TaskControlsProps> = ({ task, actions, reverting, onReverting, effectSummaries }) => {
  if (!isActiveTask(task.status)) return <RevertControl task={task} actions={actions} reverting={reverting} onReverting={onReverting} effectSummaries={effectSummaries} />;
  const { busy, error } = actions;
  // `input_required` aspetta la scheda di approvazione: pausa e ripresa non c'entrano, annullare sì
  // Un lavoro esterno non si mette in pausa: la CLI gira sul runner e si può solo annullare
  const canPause = !task.executor && (task.status === 'working' || task.status === 'submitted');
  return (
    <div className="stack-y-1">
      <div className="flex flex-wrap items-center gap-1.5">
        {canPause && (
          <button type="button" className={BUTTON} disabled={busy || task.cancel_requested} onClick={() => actions.pause(task.task_id)}>
            <Pause size={12} aria-hidden="true" /> Pausa
          </button>
        )}
        {task.status === 'paused' && !task.executor && (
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
