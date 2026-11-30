import React, { useRef } from 'react';
import { X } from 'lucide-react';
import { isActiveTask, type TaskSummary } from '../../api/tasks';
import { useConfirm } from '../../hooks/useConfirm';
import { navigate } from '../../hooks/useRoute';
import { useModalFocus } from '../../hooks/useModalFocus';
import { useTaskActions } from '../../hooks/useTaskActions';
import { formatRoute, isPlainClick, type Route } from '../../utils/route';
import { ConfirmDialog } from '../ConfirmDialog';
import { TaskControls } from '../chat/TaskControls';
import { TaskStatusChip } from '../chat/TaskCard';

interface TasksPanelProps {
  tasks: TaskSummary[];
  onClose: () => void;
  /** Un comando è andato a buon fine: si rilegge l'elenco. */
  onChanged: () => void;
}

const TaskRow: React.FC<{ task: TaskSummary; onOpen: () => void; onChanged: () => void }> = ({ task, onOpen, onChanged }) => {
  const { confirm, dialog } = useConfirm();
  const actions = useTaskActions(confirm, onChanged);
  const route: Route = { view: 'chat', threadId: task.thread_id };
  const href = formatRoute(route);
  return (
    <li className="rounded-xl border border-border bg-panel/60 p-3 stack-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <TaskStatusChip status={task.status} />
        {isActiveTask(task.status) && task.steps_done > 0 && (
          <span className="text-xs text-fg-muted">
            {task.steps_done} {task.steps_done === 1 ? 'passo fatto' : 'passi fatti'}
          </span>
        )}
      </div>
      <a
        href={href}
        onClick={(e) => {
          if (!isPlainClick(e)) return;
          e.preventDefault();
          navigate(route);
          onOpen();
        }}
        className="block text-xs text-fg hover:text-accent-text underline-offset-2 hover:underline [overflow-wrap:anywhere]"
      >
        {task.request}
      </a>
      {task.current_step && <p className="text-xs text-fg-muted [overflow-wrap:anywhere]">In corso: {task.current_step}</p>}
      <TaskControls task={task} actions={actions} />
      <ConfirmDialog request={dialog.request} onAnswer={dialog.onAnswer} />
    </li>
  );
};

/** Pannello "Attività": i task attivi e quelli finiti di recente, ognuno con il link alla sua conversazione. Cassetto a destra, a tutta larghezza sotto `sm`. */
export const TasksPanel: React.FC<TasksPanelProps> = ({ tasks, onClose, onChanged }) => {
  const ref = useRef<HTMLDivElement>(null);
  useModalFocus(ref, { active: true, onClose });
  const active = tasks.filter((t) => isActiveTask(t.status));
  const recent = tasks.filter((t) => !isActiveTask(t.status));

  const section = (title: string, items: TaskSummary[]) =>
    items.length > 0 && (
      <section aria-label={title} className="stack-y-2">
        <h3 className="text-xs font-semibold text-fg-muted uppercase tracking-wide">{title}</h3>
        <ul className="stack-y-2">
          {items.map((t) => (
            <TaskRow key={t.task_id} task={t} onOpen={onClose} onChanged={onChanged} />
          ))}
        </ul>
      </section>
    );

  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-bg/70 backdrop-blur-sm" onClick={onClose}>
      <div
        ref={ref}
        role="dialog"
        aria-modal="true"
        aria-label="Attività"
        onClick={(e) => e.stopPropagation()}
        className="w-full sm:max-w-sm h-full bg-panel border-l border-border shadow-xl flex flex-col"
      >
        <div className="h-14 shrink-0 px-4 flex items-center justify-between border-b border-border">
          <h2 className="text-sm font-semibold text-fg">Attività</h2>
          <button
            type="button"
            onClick={onClose}
            aria-label="Chiudi"
            className="p-1.5 rounded-lg text-fg-muted hover:text-fg hover:bg-panel-hover cursor-pointer"
          >
            <X size={16} aria-hidden="true" />
          </button>
        </div>
        <div className="flex-1 overflow-y-auto p-4 stack-y-4">
          {tasks.length === 0 && <p className="text-xs text-fg-muted">Nessuna attività in corso né recente.</p>}
          {section('In corso', active)}
          {section('Finite di recente', recent)}
        </div>
      </div>
    </div>
  );
};
