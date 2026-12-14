import React, { useEffect, useState } from 'react';
import { CheckCircle2, ChevronDown, ChevronRight, ListChecks, MessageSquarePlus, Pencil, Undo2, XCircle } from 'lucide-react';
import { isActiveTask, type TaskRef, type TaskSummary } from '../../api/tasks';
import { useConfirm } from '../../hooks/useConfirm';
import { useTaskActions } from '../../hooks/useTaskActions';
import { useTaskLive } from '../../hooks/useTaskLive';
import { TONE_CLASSES, pendingEffects, taskStatusInfo } from '../../utils/taskLabels';
import { ConfirmDialog } from '../ConfirmDialog';
import { TaskControls } from './TaskControls';
import { TaskDetailsLink } from './TaskDetailsLink';
import { TaskNoteForm } from './TaskNoteForm';

interface TaskCardProps {
  taskRef: TaskRef;
  /** Il testo corto della risposta immediata ("Ci penso io…"). */
  text?: string;
  /** La scheda ha visto il task finire: la conversazione rilegge la cronologia. */
  onFinished?: (task: TaskSummary) => void;
  /** La scheda ha visto il task fermarsi su un'approvazione: la conversazione rilegge la cronologia, che ha la richiesta. */
  onNeedsInput?: (task: TaskSummary) => void;
  /** L'elenco dei passi parte aperto (il dettaglio di un blocco chiuso). */
  stepsOpen?: boolean;
  /** Il link "Dettagli" alla pagina del task; spento dove c'è già (il blocco chiuso). */
  detailsLink?: boolean;
}

export const TaskStatusChip: React.FC<{ status: string }> = ({ status }) => {
  const { label, tone } = taskStatusInfo(status);
  return <span className={`px-2 py-0.5 rounded-full text-xs font-medium w-fit ${TONE_CLASSES[tone]}`}>{label}</span>;
};

/** Scheda di un task nella conversazione: stato, passo in corso, passi fatti, comandi e dettaglio dei passi. */
export const TaskCard: React.FC<TaskCardProps> = ({ taskRef, text, onFinished, onNeedsInput, stepsOpen = false, detailsLink = true }) => {
  const [expanded, setExpanded] = useState(stepsOpen);
  const [reverting, setReverting] = useState(false);
  const { task, status, merge, refresh } = useTaskLive(taskRef.task_id, taskRef.status, onFinished, onNeedsInput);
  const { confirm, dialog } = useConfirm();
  const actions = useTaskActions(confirm, merge);

  // Dopo "Annulla quello che ha fatto" la scheda rilegge ogni 3 s finché il ritorno indietro non è finito
  // `reverted_at` si scrive quando il ritorno indietro parte: finito è `revert_done`
  const revertDone = !!task?.revert_done;
  useEffect(() => {
    if (!reverting) return;
    if (revertDone) {
      setReverting(false);
      if (task) onFinished?.(task);
      return;
    }
    const timer = setInterval(() => void refresh(), 3000);
    return () => clearInterval(timer);
  }, [reverting, revertDone, refresh, task, onFinished]);

  // Passi chiusi, note, modifiche e annullamenti, nell'ordine in cui sono arrivati
  const steps = (task?.events ?? []).filter(
    (e) => (e.type === 'step' && e.data?.phase === 'end') || e.type === 'note' || e.type === 'effect' || e.type === 'revert'
  );
  const stepsDone = task?.steps_done ?? 0;

  return (
    <div className="stack-y-2 min-w-0" data-testid="task-card">
      {text && <p className="text-xs sm:text-sm">{text}</p>}
      <div className="rounded-xl border border-border bg-panel/60 p-3 stack-y-2">
        <div className="flex flex-wrap items-center gap-2">
          <ListChecks size={14} className="text-accent-text shrink-0" aria-hidden="true" />
          <TaskStatusChip status={status} />
          <span className="text-xs text-fg-muted">
            {stepsDone} {stepsDone === 1 ? 'passo fatto' : 'passi fatti'}
          </span>
          {detailsLink && <TaskDetailsLink taskId={taskRef.task_id} className="ml-auto" />}
        </div>
        <p className="text-xs text-fg [overflow-wrap:anywhere]">{task?.request ?? taskRef.request}</p>
        {task?.current_step && isActiveTask(status) && <p className="text-xs text-fg-muted [overflow-wrap:anywhere]">In corso: {task.current_step}</p>}
        {task?.status_reason && status !== 'completed' && (
          <p className="text-xs text-fg-muted [overflow-wrap:anywhere]">{task.status_reason}</p>
        )}
        <TaskControls
          task={{ task_id: taskRef.task_id, status, cancel_requested: task?.cancel_requested, reverted_at: task?.reverted_at, revert_done: task?.revert_done, effects: task?.effects }}
          effectSummaries={pendingEffects(task?.events ?? [])}
          actions={actions}
          reverting={reverting}
          onReverting={() => setReverting(true)}
        />
        <TaskNoteForm
          taskId={taskRef.task_id}
          status={status}
          busy={actions.busy}
          onSend={async (text) => {
            const result = await actions.addNote(taskRef.task_id, text);
            if (result.accepted) await refresh();
            return result;
          }}
        />
        {steps.length > 0 && (
          <div>
            <button
              type="button"
              aria-expanded={expanded}
              onClick={() => setExpanded((v) => !v)}
              className="inline-flex items-center gap-1 text-xs text-fg-muted hover:text-fg cursor-pointer"
            >
              {expanded ? <ChevronDown size={12} aria-hidden="true" /> : <ChevronRight size={12} aria-hidden="true" />}
              {expanded ? 'Nascondi i passi' : 'Mostra i passi'}
            </button>
            {expanded && (
              <ol aria-label="Passi del task" className="mt-1 stack-y-1">
                {steps.map((e, i) =>
                  e.type === 'effect' ? (
                    <li key={e.id ?? i} className="flex flex-wrap items-start gap-1.5 text-xs text-fg-muted [overflow-wrap:anywhere]">
                      <Pencil size={12} className="text-accent-text shrink-0 mt-0.5" aria-hidden="true" />
                      <span>Modifica: {e.data.summary || e.data.tool}</span>
                      <span className="px-1.5 rounded-full border border-border text-[11px]">
                        {e.data.reversible ? 'annullabile' : 'da annullare a mano'}
                      </span>
                      {!e.data.reversible && e.data.note && <span>{e.data.note}</span>}
                    </li>
                  ) : e.type === 'revert' ? (
                    <li key={e.id ?? i} className="flex items-start gap-1.5 text-xs text-fg-muted [overflow-wrap:anywhere]">
                      {e.data.ok ? (
                        <Undo2 size={12} className="text-emerald-400 shrink-0 mt-0.5" aria-hidden="true" />
                      ) : (
                        <XCircle size={12} className="text-rose-400 shrink-0 mt-0.5" aria-hidden="true" />
                      )}
                      <span>{e.data.ok ? `Annullata: ${e.data.tool}` : `Non annullata: ${e.data.tool}${e.data.error ? ` — ${e.data.error}` : ''}`}</span>
                    </li>
                  ) : e.type === 'note' ? (
                    <li key={e.id ?? i} className="flex items-start gap-1.5 text-xs text-fg-muted [overflow-wrap:anywhere]">
                      <MessageSquarePlus size={12} className="text-accent-text shrink-0 mt-0.5" aria-hidden="true" />
                      <span>Nota: {e.data.text}</span>
                    </li>
                  ) : (
                  <li key={e.id ?? i} className="flex items-start gap-1.5 text-xs text-fg-muted [overflow-wrap:anywhere]">
                    {e.data.ok === false ? (
                      <XCircle size={12} className="text-rose-400 shrink-0 mt-0.5" aria-label="Non riuscito" />
                    ) : (
                      <CheckCircle2 size={12} className="text-emerald-400 shrink-0 mt-0.5" aria-label="Riuscito" />
                    )}
                    <span>
                      {e.data.summary || e.data.tool || `Passo ${i + 1}`}
                      {/* Ciò che il modello ha scritto prima del passo (ISS-64) */}
                      {e.data.note && (i === 0 || steps[i - 1].data?.index !== e.data.index) && (
                        <span className="block text-fg [overflow-wrap:anywhere]" data-testid="step-note">
                          {e.data.note}
                        </span>
                      )}
                    </span>
                  </li>
                  )
                )}
              </ol>
            )}
          </div>
        )}
      </div>
      <ConfirmDialog request={dialog.request} onAnswer={dialog.onAnswer} />
    </div>
  );
};
