import React, { useState } from 'react';
import { ChevronDown, ChevronRight, ShieldAlert, ShieldCheck } from 'lucide-react';
import type { AgentMode, FormattedMessage } from '../../api/chat';
import type { ModelRef } from '../../api/providers';
import type { ModelCatalog } from '../../hooks/useModelCatalog';
import { approvalOutcome, isPendingApproval, taskBlockLine, type TaskBlockData } from '../../utils/taskBlocks';
import { ChatMessage, type MessageActions } from './ChatMessage';
import { TaskCard } from './TaskCard';

interface TaskBlockProps {
  block: TaskBlockData;
  threadId: string | null;
  /** L'ultimo messaggio del blocco è l'ultimo della conversazione. */
  isLast: boolean;
  isLoading: boolean;
  isPaused: boolean;
  actions: MessageActions;
  models: ModelCatalog;
  editDefaults: { mode: AgentMode | 'auto'; model: ModelRef | null };
}

const OUTCOME_LABELS: Record<string, string> = {
  approved: 'approvata',
  denied: 'rifiutata',
  expired: 'scaduta',
  canceled: 'annullata con il task',
};

/** Con la decisione presa in questa pagina (la riga del task non è ancora riletta) l'esito è quello della scheda. */
const LOCAL_ACTIONS: Record<string, string> = { approve: 'approved', approve_thread: 'approved', approve_always: 'approved', deny: 'denied' };

/** Che cosa chiedeva l'approvazione: l'anteprima del comando, o il tool. */
function approvalWhat(m: FormattedMessage): string {
  const step = m.execution_trace?.find((t) => t.approval_required);
  return m.command_preview || step?.command_preview || step?.tool_name || m.tool_used || 'un tool';
}

/** Una richiesta già decisa, nel dettaglio di un blocco chiuso: che cosa chiedeva e com'è andata. */
const ApprovalRow: React.FC<{ message: FormattedMessage; outcome: string | null }> = ({ message, outcome }) => {
  const decided = outcome ?? (message.approval_action ? LOCAL_ACTIONS[message.approval_action] ?? null : null);
  const Icon = decided === 'approved' ? ShieldCheck : ShieldAlert;
  return (
    <p className="flex items-start gap-1.5 text-xs text-fg-muted [overflow-wrap:anywhere]" data-testid="approval-row">
      <Icon size={12} className="shrink-0 mt-0.5 text-accent-text" aria-hidden="true" />
      <span>
        Approvazione: <span className="font-mono text-fg">{approvalWhat(message)}</span>
        {decided && <> — {OUTCOME_LABELS[decided] ?? decided}</>}
      </span>
    </p>
  );
};

/**
 * Le richieste in background come un blocco solo (W18, ISS-65). Finché il task lavora: la scheda con lo stato vivo, e in
 * cima le approvazioni che aspettano l'utente (mai nascoste). A risultato arrivato: solo il risultato, con una riga chiusa
 * sopra ("In background · 3 passi · 27 s · 1 approvazione") che apre la scheda, le approvazioni con il loro esito e i passi.
 * Nessun messaggio si cancella: è la vista.
 */
export const TaskBlock: React.FC<TaskBlockProps> = ({ block, threadId, isLast, isLoading, isPaused, actions, models, editDefaults }) => {
  const [open, setOpen] = useState(false);
  const { summary, result } = block;
  const pending = block.approvals.filter((m) => isPendingApproval(m, block));
  const decided = block.approvals.filter((m) => !pending.includes(m));
  // Lo stato salvato nel messaggio di presa in carico è quello di allora: la riga del task, riletta con la cronologia, è più recente
  const card: FormattedMessage = summary && block.card.task ? { ...block.card, task: { ...block.card.task, status: summary.status } } : block.card;
  const common = { threadId, isLoading, isPaused, actions, models, editDefaults };

  return (
    <div className="stack-y-3 sm:stack-y-4 min-w-0" data-testid="task-block" data-task-id={block.taskId}>
      {pending.map((m) => (
        <ChatMessage key={m.id} message={m} isLast={isLast && !result && m === pending[pending.length - 1]} {...common} />
      ))}

      {result ? (
        <>
          {/* Allineata alla colonna delle bolle: avatar (w-7 / w-8) più il suo spazio */}
          <div className="max-w-3xl mr-auto pl-9 sm:pl-11 min-w-0">
            <button
              type="button"
              aria-expanded={open}
              onClick={() => setOpen((v) => !v)}
              className="inline-flex items-center gap-1 text-xs text-fg-muted hover:text-fg cursor-pointer"
            >
              {open ? <ChevronDown size={12} aria-hidden="true" /> : <ChevronRight size={12} aria-hidden="true" />}
              <span>{taskBlockLine(summary, block.approvals.length)}</span>
            </button>
            {open && (
              <div className="mt-1.5 stack-y-2 sm:max-w-xl" data-testid="task-block-details">
                {card.task && (
                  <TaskCard taskRef={card.task} text={card.content} onFinished={actions.onTaskFinished} stepsOpen />
                )}
                {decided.map((m) => (
                  <ApprovalRow key={m.id} message={m} outcome={approvalOutcome(m, summary)} />
                ))}
              </div>
            )}
          </div>
          {block.others.map((m) => (
            <ChatMessage key={m.id} message={m} isLast={false} {...common} />
          ))}
          <ChatMessage message={result} isLast={isLast} {...common} />
        </>
      ) : (
        <ChatMessage message={card} isLast={isLast && pending.length === 0} {...common} />
      )}
    </div>
  );
};
