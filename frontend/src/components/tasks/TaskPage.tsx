import React, { useEffect, useMemo, useState } from 'react';
import { ArrowLeft, ListChecks, Menu } from 'lucide-react';
import type { FormattedMessage } from '../../api/chat';
import { isActiveTask } from '../../api/tasks';
import { getThreadDetails } from '../../api/threads';
import { useConfirm } from '../../hooks/useConfirm';
import { useCliName } from '../../hooks/useExecutors';
import { useModelCatalog } from '../../hooks/useModelCatalog';
import { navigate } from '../../hooks/useRoute';
import { useTaskActions } from '../../hooks/useTaskActions';
import { useTaskLive } from '../../hooks/useTaskLive';
import { formatRoute, isPlainClick, type Route } from '../../utils/route';
import {
  DELEGATION_LABELS,
  EFFORT_LABELS,
  MODE_LABELS,
  SECURITY_LABELS,
  elapsedLabel,
  formatWhen,
  pendingEffects,
} from '../../utils/taskLabels';
import { buildTimeline, taskNotes, type ApprovalItem } from '../../utils/taskTimeline';
import { ApprovalRow } from '../chat/TaskBlock';
import { OUTCOME_LABELS } from '../../utils/taskBlocks';
import { ChatMessage } from '../chat/ChatMessage';
import { TaskStatusChip } from '../chat/TaskCard';
import { TaskControls } from '../chat/TaskControls';
import { TaskNoteForm } from '../chat/TaskNoteForm';
import { ConfirmDialog } from '../ConfirmDialog';
import { ExternalInfo, PublishControl } from './TasksPanel';
import { TaskTimeline } from './TaskTimeline';
import { markResolvedApprovals } from '../../utils/chatMessages';

interface TaskPageProps {
  taskId: string;
  onOpenMobileSidebar?: () => void;
}

const Section: React.FC<{ id: string; title: string; children: React.ReactNode }> = ({ id, title, children }) => (
  <section aria-labelledby={id} className="rounded-xl border border-border bg-panel/60 p-3 sm:p-4 stack-y-2 min-w-0">
    <h3 id={id} className="text-xs font-semibold text-fg-muted uppercase tracking-wide">
      {title}
    </h3>
    {children}
  </section>
);

const Fact: React.FC<{ label: string; children: React.ReactNode }> = ({ label, children }) => (
  <div className="min-w-0">
    <dt className="text-[11px] text-fg-muted">{label}</dt>
    <dd className="text-xs text-fg [overflow-wrap:anywhere]">{children}</dd>
  </div>
);

/** Un secondo alla volta finché `running`: per la durata di un task che lavora. */
function useNow(running: boolean): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!running) return;
    setNow(Date.now());
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [running]);
  return now;
}

const hasRequest = (m: FormattedMessage, requestId: string) =>
  m.request_id === requestId || Boolean(m.execution_trace?.some((t) => t.request_id === requestId));

/** I modelli e i campi delle opzioni con cui il task è partito, come li dice la chat. */
function routeDecisionLine(decision?: { mode?: string; web_search_needed?: boolean; effort?: string }): string | null {
  if (!decision) return null;
  const parts: string[] = [];
  if (decision.mode) parts.push(`Modalità: ${MODE_LABELS[decision.mode] ?? decision.mode}`);
  if (decision.web_search_needed !== undefined) parts.push(`Ricerca web: ${decision.web_search_needed ? 'sì' : 'no'}`);
  if (decision.effort) parts.push(`Impegno: ${EFFORT_LABELS[decision.effort] ?? decision.effort}`);
  return parts.length ? parts.join(' · ') : null;
}

/**
 * La pagina di un task in background (W17, ISS-63): cosa gli è stato dato, che cosa sta facendo o ha fatto, passo per passo,
 * il risultato. Il registro del task è la fonte; finché lavora lo stream lo anticipa. Le approvazioni in attesa e i
 * comandi sono quelli della chat.
 */
export const TaskPage: React.FC<TaskPageProps> = ({ taskId, onOpenMobileSidebar }) => {
  const { confirm, dialog } = useConfirm();
  const { task, status, refresh, merge, missing, liveNote } = useTaskLive(taskId, 'completed');
  const actions = useTaskActions(confirm, merge);
  const models = useModelCatalog();
  const cliName = useCliName();
  const [messages, setMessages] = useState<FormattedMessage[]>([]);
  // Le scelte fatte da questa pagina, finché la conversazione non si rilegge
  const [resolved, setResolved] = useState<ReadonlyMap<string, string>>(new Map());
  const [reverting, setReverting] = useState(false);
  const active = !!task && isActiveTask(status);
  const now = useNow(active);

  // La conversazione ha le richieste di approvazione e il risultato: si rilegge quando il task cambia in modo che li riguarda
  const threadId = task?.thread_id;
  const historyKey = task ? [task.status, task.result_message_id ?? '', (task.approvals ?? []).map((a) => `${a.request_id}:${a.decision ?? ''}`).join(',')].join('|') : '';
  useEffect(() => {
    if (!threadId) return;
    let alive = true;
    getThreadDetails(threadId)
      .then((details) => alive && setMessages(markResolvedApprovals(details.messages ?? [])))
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, [threadId, historyKey]);

  // Dopo "Annulla quello che ha fatto" si rilegge ogni 3 s finché il ritorno indietro non è finito
  const revertDone = !!task?.revert_done;
  useEffect(() => {
    if (!reverting) return;
    if (revertDone) {
      setReverting(false);
      return;
    }
    const timer = setInterval(() => void refresh(), 3000);
    return () => clearInterval(timer);
  }, [reverting, revertDone, refresh]);

  const items = useMemo(() => buildTimeline(task?.events ?? [], status), [task?.events, status]);
  const notes = taskNotes(items);

  const chatRoute: Route = { view: 'chat', threadId: task?.thread_id ?? null };
  const backLink = (
    <a
      href={formatRoute(chatRoute)}
      onClick={(e) => {
        if (!isPlainClick(e)) return;
        e.preventDefault();
        navigate(chatRoute);
      }}
      className="inline-flex items-center gap-1 text-xs text-accent-text underline-offset-2 hover:underline shrink-0"
    >
      <ArrowLeft size={12} aria-hidden="true" /> Torna alla conversazione
    </a>
  );

  const header = (
    <div className="p-2.5 sm:p-3.5 border-b border-border bg-panel-header/40 backdrop-blur-md flex items-center gap-2 sm:gap-3 shrink-0 min-w-0">
      {onOpenMobileSidebar && (
        <button
          type="button"
          onClick={onOpenMobileSidebar}
          className="md:hidden p-1.5 text-fg-muted hover:text-fg hover:bg-panel rounded-lg transition shrink-0 cursor-pointer"
          title="Apri menu principale"
          aria-label="Apri menu principale"
        >
          <Menu size={20} aria-hidden="true" />
        </button>
      )}
      <div className="w-8 h-8 sm:w-9 sm:h-9 rounded-xl bg-accent/15 border border-accent/30 flex items-center justify-center text-accent-text shadow-xs shrink-0">
        <ListChecks size={18} aria-hidden="true" />
      </div>
      <h2 className="font-semibold text-xs sm:text-sm text-fg truncate min-w-0">Attività</h2>
      <div className="ml-auto">{task ? backLink : null}</div>
    </div>
  );

  if (!task) {
    return (
      <div className="flex-1 flex flex-col h-full overflow-hidden bg-background min-w-0">
        {header}
        <p role={missing ? 'alert' : 'status'} className="p-4 text-xs text-fg-muted">
          {missing ? 'Questa attività non esiste più.' : 'Caricamento…'}
        </p>
      </div>
    );
  }

  const info = task.request_info ?? {};
  const decision = routeDecisionLine(info.route_decision);
  const duration = task.started_at ? elapsedLabel(task.started_at, active ? now : task.finished_at) : null;
  const modelLine = task.executor
    ? `${cliName(task.executor)}${task.repo ? ` · ${task.repo}` : ''}`
    : [task.provider, info.model].filter(Boolean).join(' · ');

  const approvalMessage = (item: ApprovalItem) =>
    messages.find((m) => m.id === item.messageId) ?? messages.find((m) => item.requestId && hasRequest(m, item.requestId));
  const renderApproval = (item: ApprovalItem): React.ReactNode => {
    const message = approvalMessage(item);
    if (!item.decision && active) {
      if (!message) return <p className="text-xs text-amber-300">In attesa della tua approvazione.</p>;
      return (
        <ChatMessage
          message={resolved.has(item.requestId) ? { ...message, approval_resolved: true, approval_action: resolved.get(item.requestId) } : message}
          isLast={false}
          isLoading={false}
          isPaused={false}
          actions={{
            onExecutePlan: () => {},
            onOpenImage: () => {},
            onApprovalResolved: (requestId, action) => {
              setResolved((prev) => new Map(prev).set(requestId, action));
              void refresh();
            },
            onTaskFinished: () => void refresh(),
          }}
          models={models}
          editDefaults={{ mode: 'auto', model: null }}
        />
      );
    }
    if (message) return <ApprovalRow message={message} outcome={item.decision} />;
    return <p className="text-xs text-fg-muted">Approvazione{item.decision ? ` — ${OUTCOME_LABELS[item.decision] ?? item.decision}` : ''}</p>;
  };

  const result = active
    ? null
    : messages.find((m) => m.id === task.result_message_id) ??
      [...messages].reverse().find((m) => m.sender === 'assistant' && m.task_id === task.task_id && !m.approval_required && !m.task);

  return (
    <div className="flex-1 flex flex-col h-full overflow-hidden bg-background min-w-0">
      {header}
      <div className="flex-1 overflow-y-auto">
        <div className="max-w-3xl mx-auto p-3 sm:p-5 stack-y-3 sm:stack-y-4">
          <section aria-label="Stato del task" className="rounded-xl border border-border bg-panel/60 p-3 sm:p-4 stack-y-3 min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <TaskStatusChip status={status} />
              {task.status_reason && status !== 'completed' && <span className="text-xs text-fg-muted [overflow-wrap:anywhere]">{task.status_reason}</span>}
            </div>
            <dl className="grid grid-cols-2 sm:grid-cols-3 gap-x-3 gap-y-2" aria-label="Dati del task">
              {modelLine && <Fact label={task.executor ? 'Agente esterno' : 'Modello'}>{modelLine}</Fact>}
              {info.security_mode && <Fact label="Sicurezza">{SECURITY_LABELS[info.security_mode] ?? info.security_mode}</Fact>}
              {info.delegation && <Fact label="In background">{DELEGATION_LABELS[info.delegation] ?? info.delegation}</Fact>}
              <Fact label="Creato">{formatWhen(task.created_at)}</Fact>
              {task.started_at && <Fact label="Avviato">{formatWhen(task.started_at)}</Fact>}
              {duration && <Fact label={active ? 'Durata finora' : 'Durata'}>{duration}</Fact>}
              <Fact label="Passi fatti">{task.steps_done}</Fact>
            </dl>
            <ExternalInfo task={task} />
            <PublishControl task={task} confirm={confirm} onChanged={() => void refresh()} />
            <TaskControls
              task={task}
              effectSummaries={pendingEffects(task.events ?? [])}
              actions={actions}
              reverting={reverting}
              onReverting={() => setReverting(true)}
            />
            <TaskNoteForm
              taskId={task.task_id}
              status={status}
              busy={actions.busy}
              onSend={async (text) => {
                const sent = await actions.addNote(task.task_id, text);
                if (sent.accepted) await refresh();
                return sent;
              }}
            />
          </section>

          <Section id="task-request" title="Richiesta">
            <p className="text-xs sm:text-sm text-fg whitespace-pre-wrap [overflow-wrap:anywhere]">{task.request}</p>
            {decision && <p className="text-xs text-fg-muted">{decision}</p>}
            {notes.length > 0 && (
              <div className="stack-y-1">
                <p className="text-[11px] text-fg-muted">Note aggiunte dopo</p>
                <ul className="stack-y-1" aria-label="Note aggiunte dopo">
                  {notes.map((n) => (
                    <li key={n.key} className="text-xs text-fg [overflow-wrap:anywhere]">
                      {n.text}
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </Section>

          <Section id="task-timeline" title="Cronologia">
            {items.length > 0 || liveNote ? <TaskTimeline items={items} liveNote={liveNote} renderApproval={renderApproval} /> : null}
            {!items.some((i) => i.kind === 'step') && !liveNote && (
              <p className="text-xs text-fg-muted">{active ? 'Nessun passo ancora.' : 'Il task non ha registrato passi.'}</p>
            )}
          </Section>

          <Section id="task-result" title="Risultato">
            {result ? (
              <ChatMessage
                message={result}
                isLast={false}
                isLoading={false}
                isPaused={false}
                actions={{ onExecutePlan: () => {}, onOpenImage: () => {} }}
                models={models}
                editDefaults={{ mode: 'auto', model: null }}
              />
            ) : (
              <p className="text-xs text-fg-muted">{active ? 'Il risultato comparirà qui quando il task ha finito.' : 'Il risultato non è nella conversazione.'}</p>
            )}
          </Section>
        </div>
      </div>
      <ConfirmDialog request={dialog.request} onAnswer={dialog.onAnswer} />
    </div>
  );
};
