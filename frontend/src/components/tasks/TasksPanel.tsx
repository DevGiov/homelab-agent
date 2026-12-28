import React, { useRef, useState } from 'react';
import { ChevronDown, ChevronRight, Plus, Upload, X } from 'lucide-react';
import { isActiveTask, publishTask, type PublishedBranch, type TaskSummary } from '../../api/tasks';
import { useConfirm, type Confirm } from '../../hooks/useConfirm';
import { useCliName, useExecutors } from '../../hooks/useExecutors';
import { navigate } from '../../hooks/useRoute';
import { useModalFocus } from '../../hooks/useModalFocus';
import { useTaskActions } from '../../hooks/useTaskActions';
import { formatRoute, isPlainClick, type Route } from '../../utils/route';
import { formatDuration } from '../../utils/taskBlocks';
import { formatWhen } from '../../utils/taskLabels';
import { formatApiError } from '../../utils/error';
import { ConfirmDialog } from '../ConfirmDialog';
import { TaskControls } from '../chat/TaskControls';
import { TaskStatusChip } from '../chat/TaskCard';
import { ExternalTaskForm } from './ExternalTaskForm';
import { CI_WARNING, touchesCi } from '../../utils/branchLabels';

/** Cosa la conversazione aperta concede a un lavoro esterno nuovo. */
export interface ExternalScope {
  /** Perché da qui non si avvia, se non si può. */
  blocked?: string;
  isolated?: boolean;
  clean?: boolean;
}

interface TasksPanelProps {
  /** La conversazione aperta: un lavoro esterno nuovo si aggiunge a quella. */
  threadId?: string | null;
  conversation?: ExternalScope;
  tasks: TaskSummary[];
  onClose: () => void;
  /** Un comando è andato a buon fine: si rilegge l'elenco. */
  onChanged: () => void;
}

/** Il lavoro esterno: da dove è partito, se si pubblica da solo e, a fine lavoro, ramo, modifiche (richiudibili) e test. */
export const ExternalInfo: React.FC<{ task: TaskSummary }> = ({ task }) => {
  const [open, setOpen] = useState(false);
  const ext = task.external;
  const selfPublish = !!task.publish && isActiveTask(task.status);
  // Quello usato, a lavoro finito; prima, quello chiesto
  const model = ext?.model ?? task.model;
  if (!ext && !task.base_ref && !model && !selfPublish) return null;
  const tests = ext?.tests;
  const testLine = !tests ? null : tests.timed_out ? 'Test oltre il tempo' : tests.exit_code === 0 ? 'Test passati' : `Test falliti (codice ${tests.exit_code})`;
  return (
    <div className="stack-y-1 text-xs">
      {task.base_ref && (
        <p className="text-fg-muted [overflow-wrap:anywhere]">
          Partito da <code className="font-mono text-fg">{task.base_ref}</code>
        </p>
      )}
      {model && (
        <p className="text-fg-muted [overflow-wrap:anywhere]">
          Modello: <code className="font-mono text-fg">{model}</code>
        </p>
      )}
      {selfPublish && <p className="text-fg-muted">Alla fine il ramo si pubblica da solo.</p>}
      {ext?.branch && (
        <p className="text-fg-muted [overflow-wrap:anywhere]">
          Ramo: <code className="font-mono text-fg">{ext.branch}</code>
          {ext.branch_deleted ? ' (eliminato)' : ''}
        </p>
      )}
      {ext?.diff_stat && (
        <div>
          <button
            type="button"
            onClick={() => setOpen((o) => !o)}
            aria-expanded={open}
            className="inline-flex items-center gap-1 text-fg-muted hover:text-fg cursor-pointer"
          >
            {open ? <ChevronDown size={12} aria-hidden="true" /> : <ChevronRight size={12} aria-hidden="true" />} Modifiche
          </button>
          {open && <pre className="mt-1 p-2 rounded-lg bg-bg/60 border border-border font-mono text-[11px] text-fg whitespace-pre-wrap [overflow-wrap:anywhere]">{ext.diff_stat}</pre>}
        </div>
      )}
      {testLine && <p className={tests && !tests.timed_out && tests.exit_code === 0 ? 'text-emerald-300' : 'text-amber-300'}>{testLine}</p>}
    </div>
  );
};

/** "Pubblica il ramo" di un lavoro esterno con un commit, oppure dove e quando è stato pubblicato. Pubblica solo l'utente, dopo la conferma. */
export const PublishControl: React.FC<{ task: TaskSummary; confirm: Confirm; onChanged: () => void }> = ({ task, confirm, onChanged }) => {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [justPublished, setJustPublished] = useState<PublishedBranch | null>(null);
  const ext = task.external;
  if (!task.executor || !ext || !ext.commit || isActiveTask(task.status)) return null;
  if (ext.branch_deleted) return null; // il ramo non c'è più, né qui né sul remoto
  const published = justPublished ?? ext.published ?? null;
  if (published) return <PublishedLine published={published} />;
  if (task.reverted_at) return null; // il ritorno indietro è partito: niente da pubblicare

  const publish = async () => {
    const where = ext.published?.remote ? `sul remoto ${ext.published.remote}` : `sul remoto origin del repository ${task.repo ?? ''}`.trim();
    const ok = await confirm({
      title: `Pubblicare il ramo ${ext.branch ?? `agent/${ext.job_id}`}?`,
      message: `Il ramo va ${where}, così com'è, senza toccare il ramo principale. Se il repository è pubblico, il codice sarà visibile a tutti.${touchesCi(ext.changed_paths) ? CI_WARNING : ''}`,
      confirmLabel: 'Pubblica',
    });
    if (!ok) return;
    setBusy(true);
    setError(null);
    try {
      const updated = await publishTask(task.task_id);
      setJustPublished(updated.external?.published ?? null);
      onChanged();
    } catch (err) {
      setError(formatApiError(err, 'Pubblicazione non riuscita'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="stack-y-1">
      <button
        type="button"
        onClick={publish}
        disabled={busy}
        className="inline-flex items-center gap-1 px-2 py-1 rounded-lg border border-border text-xs text-fg-muted hover:text-fg hover:bg-panel-hover transition cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
      >
        <Upload size={12} aria-hidden="true" /> Pubblica il ramo
      </button>
      {error && (
        <p role="alert" className="text-xs text-rose-400 [overflow-wrap:anywhere]">
          {error}
        </p>
      )}
    </div>
  );
};

const PublishedLine: React.FC<{ published: PublishedBranch }> = ({ published }) => (
  <p className="text-xs text-fg-muted [overflow-wrap:anywhere]">
    Pubblicato su <span className="text-fg">{published.remote ?? 'origin'}</span>
    {published.at ? ` il ${formatWhen(published.at)}` : ''}
    {published.compare_url?.startsWith('https://') && (
      <>
        {' · '}
        <a href={published.compare_url} target="_blank" rel="noopener noreferrer" className="text-accent-text underline-offset-2 hover:underline">
          Apri il confronto
        </a>
      </>
    )}
  </p>
);

export const TaskRow: React.FC<{ task: TaskSummary; onOpen: () => void; onChanged: () => void }> = ({ task, onOpen, onChanged }) => {
  const { confirm, dialog } = useConfirm();
  const actions = useTaskActions(confirm, onChanged);
  const cliName = useCliName();
  const pageRoute: Route = { view: 'task', taskId: task.task_id };
  const chatRoute: Route = { view: 'chat', threadId: task.thread_id };
  const open = (route: Route) => (e: React.MouseEvent) => {
    if (!isPlainClick(e)) return;
    e.preventDefault();
    navigate(route);
    onOpen();
  };
  const active = isActiveTask(task.status);
  const duration = active ? null : formatDuration(task.started_at, task.finished_at);
  return (
    <li id={`task-${task.task_id}`} className="rounded-xl border border-border bg-panel/60 p-3 stack-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <TaskStatusChip status={task.status} />
        {task.executor && (
          <span data-testid="external-label" className="px-1.5 py-0.5 rounded-sm text-xs font-medium border border-border text-fg-muted [overflow-wrap:anywhere]">
            {cliName(task.executor)}
            {task.repo ? ` · ${task.repo}` : ''}
          </span>
        )}
        {task.steps_done > 0 && (
          <span className="text-xs text-fg-muted">
            {task.steps_done} {task.steps_done === 1 ? 'passo fatto' : 'passi fatti'}
          </span>
        )}
        {duration && <span className="text-xs text-fg-muted">{duration}</span>}
      </div>
      {/* La richiesta apre la pagina del task; la conversazione che l'ha avviata è un link a parte */}
      <a
        href={formatRoute(pageRoute)}
        onClick={open(pageRoute)}
        className="block text-xs text-fg hover:text-accent-text underline-offset-2 hover:underline [overflow-wrap:anywhere]"
      >
        {task.request}
      </a>
      {/* Un task finito non ha un passo in corso: l'evento di inizio di un passo mai chiuso non si mostra */}
      {active && task.current_step && <p className="text-xs text-fg-muted [overflow-wrap:anywhere]">In corso: {task.current_step}</p>}
      <a href={formatRoute(chatRoute)} onClick={open(chatRoute)} className="inline-block text-xs text-fg-muted hover:text-fg underline-offset-2 hover:underline">
        Apri la conversazione
      </a>
      <ExternalInfo task={task} />
      <PublishControl task={task} confirm={confirm} onChanged={onChanged} />
      <TaskControls task={task} actions={actions} />
      <ConfirmDialog request={dialog.request} onAnswer={dialog.onAnswer} />
    </li>
  );
};

/** Pannello "Attività": i task attivi e quelli finiti di recente, ognuno con il link alla sua conversazione. Cassetto a destra, a tutta larghezza sotto `sm`. */
export const TasksPanel: React.FC<TasksPanelProps> = ({ threadId = null, conversation = {}, tasks, onClose, onChanged }) => {
  const ref = useRef<HTMLDivElement>(null);
  // Senza gli agenti esterni pronti (o col backend che non risponde) il pulsante non compare
  const executors = useExecutors();
  const [formOpen, setFormOpen] = useState(false);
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
          {executors?.ready && conversation.blocked && <p className="text-xs text-fg-muted">{conversation.blocked}</p>}
          {executors?.ready && !conversation.blocked && !formOpen && (
            <button
              type="button"
              onClick={() => setFormOpen(true)}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-border text-xs text-fg hover:bg-panel-hover cursor-pointer"
            >
              <Plus size={12} aria-hidden="true" /> Nuovo lavoro esterno
            </button>
          )}
          {executors?.ready && !conversation.blocked && formOpen && (
            <ExternalTaskForm
              info={executors}
              threadId={threadId}
              isolated={conversation.isolated}
              clean={conversation.clean}
              onCancel={() => setFormOpen(false)}
              onCreated={() => {
                setFormOpen(false);
                onChanged();
              }}
            />
          )}
          {tasks.length === 0 && <p className="text-xs text-fg-muted">Nessuna attività in corso né recente.</p>}
          {section('In corso', active)}
          {section('Finite di recente', recent)}
        </div>
      </div>
    </div>
  );
};
