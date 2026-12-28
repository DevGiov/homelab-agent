import React, { useLayoutEffect, useMemo, useRef } from 'react';
import { ArrowDown, ArrowUp, Bot, Sparkles } from 'lucide-react';
import type { AgentMode, FormattedMessage } from '../../api/chat';
import type { ModelRef } from '../../api/providers';
import type { TaskSummary } from '../../api/tasks';
import type { ModelCatalog } from '../../hooks/useModelCatalog';
import type { QueuedMessage } from '../../hooks/useTurnQueue';
import type { CompactionNote as Note } from '../../api/threadContext';
import { useOffscreen } from '../../hooks/useOffscreen';
import { useStickToBottom } from '../../hooks/useStickToBottom';
import { ChatMessage, type MessageActions } from './ChatMessage';
import { CompactionNote } from './CompactionNote';
import { QueuedMessages } from './QueuedMessages';
import { TaskBlock } from './TaskBlock';
import { ThinkingIndicator } from './ThinkingIndicator';
import { approvalDecision, approvalRequest } from '../../utils/approvalCard';
import { groupTaskMessages, isPendingApproval, type ChatItem } from '../../utils/taskBlocks';
import { STATUS_BUTTON } from '../../theme/statusFill';
import { placeCompactions } from '../../utils/compactionPlacement';
import { useAssistantName } from '../../hooks/useAssistantName';

interface MessageListProps {
  messages: FormattedMessage[];
  /** I task della conversazione: i messaggi di uno stesso task si mostrano come un blocco solo. */
  taskSummaries?: TaskSummary[];
  threadId: string | null;
  isLoading: boolean;
  isPaused: boolean;
  actions: MessageActions;
  models: ModelCatalog;
  editDefaults: { mode: AgentMode | 'auto'; model: ModelRef | null };
  /** In chiamata le frasi arrivano da sole: chi sta rileggendo più su non viene riportato in fondo. */
  inCall?: boolean;
  /** Messaggi in coda, mostrati dopo la conversazione. */
  queued?: QueuedMessage[];
  onRemoveQueued?: (queueId: string) => void;
  /** I ripiegamenti nel riassunto (W23): ognuno si mostra subito dopo il messaggio che era l'ultimo in quel momento. */
  compactions?: Note[];
}

/** Le richieste che aspettano l'utente, nell'ordine in cui si vedono, e se ognuna è l'ultimo messaggio. */
function waitingRequests(items: ChatItem[], total: number): Array<{ requestId: string; last: boolean }> {
  return items.flatMap((item) => {
    const messages =
      item.kind === 'task'
        ? item.block.approvals.filter((m) => isPendingApproval(m, item.block))
        : item.message.sender === 'assistant' && !approvalDecision(item.message)
          ? [item.message]
          : [];
    return messages.flatMap((m) => {
      const requestId = approvalRequest(m)?.requestId;
      return requestId ? [{ requestId, last: item.index === total - 1 }] : [];
    });
  });
}

const EmptyState = () => {
  const appName = useAssistantName();
  return (
    <div className="h-full flex flex-col items-center justify-center text-center p-6 text-fg-muted stack-y-4">
      <div className="w-12 h-12 sm:w-14 sm:h-14 rounded-2xl glass-card border border-border flex items-center justify-center text-accent-text shadow-lg shadow-accent/10">
        <Sparkles size={24} />
      </div>
      <div className="max-w-md stack-y-1">
        <h3 className="text-fg font-semibold text-sm">{appName}</h3>
        <p className="text-xs text-fg-muted leading-relaxed">
          Scrivi un prompt per parlare con l'agente. Le modalità sono <span className="text-accent-text font-mono">chat</span>,{' '}
          <span className="text-accent-text font-mono">ask</span>, <span className="text-accent-text font-mono">act</span> e{' '}
          <span className="text-accent-text font-mono">plan</span>.
        </p>
      </div>
    </div>
  );
};

export const MessageList: React.FC<MessageListProps> = ({
  messages,
  taskSummaries,
  threadId,
  isLoading,
  isPaused,
  actions,
  models,
  editDefaults,
  inCall = false,
  queued = [],
  onRemoveQueued,
  compactions = [],
}) => {
  const { scroller, content, away, toBottom, release } = useStickToBottom<HTMLElement>();
  const items = useMemo(() => groupTaskMessages(messages, taskSummaries), [messages, taskSummaries]);

  const notes = useMemo(() => placeCompactions(messages, items, compactions), [messages, items, compactions]);

  // Aprire una conversazione, o scriverci, porta in fondo anche chi era più su
  const written = messages.filter((m) => m.sender === 'user').length + queued.length;
  const seen = useRef({ threadId, written });
  useLayoutEffect(() => {
    const before = seen.current;
    seen.current = { threadId, written };
    if (before.threadId !== threadId || (written > before.written && !inCall)) toBottom();
  }, [threadId, written, inCall, toBottom]);

  const waiting = waitingRequests(items, messages.length);
  const needsAnswer = waiting.some((w) => w.last);
  // Una richiesta più in alto (l'utente ha scritto altro): finché non è in vista, un pulsante ci porta
  const higher = waiting.filter((w) => !w.last).at(-1)?.requestId ?? null;
  const higherSelector = higher ? `[data-approval="${higher.replace(/["\\]/g, '\\$&')}"]` : null;
  const higherHidden = useOffscreen(scroller, higherSelector, messages);
  const jumpUp = !needsAnswer && higherSelector !== null && higherHidden;
  const goToRequest = () => {
    const card = scroller.current?.querySelector<HTMLElement>(higherSelector!);
    if (!card) return;
    release();
    card.scrollIntoView({ block: 'center' });
    card.focus({ preventScroll: true });
  };

  return (
    <div className="relative flex-1 min-h-0 flex flex-col">
    {/* Regione con focus: chi usa la tastiera può scorrere i messaggi anche quando non contengono controlli */}
    <section
      ref={scroller}
      aria-label="Messaggi"
      tabIndex={0}
      className="flex-1 overflow-y-auto overscroll-y-contain px-3 sm:px-6 py-4 sm:py-6 focus-visible:outline-offset-[-2px]"
    >
      {messages.length === 0 && queued.length === 0 && !isLoading && <EmptyState />}

      <div ref={content} className="stack-y-4 sm:stack-y-6">
      {items.map((item, at) => {
        const block =
        item.kind === 'task' ? (
          <TaskBlock
            key={`task:${item.block.taskId}`}
            block={item.block}
            isLast={item.index === messages.length - 1}
            isLoading={isLoading}
            isPaused={isPaused}
            actions={actions}
            models={models}
            editDefaults={editDefaults}
          />
        ) : (
          <ChatMessage
            key={item.message.id}
            message={item.message}
            isLast={item.index === messages.length - 1}
            isLoading={isLoading}
            isPaused={isPaused}
            actions={actions}
            models={models}
            editDefaults={editDefaults}
          />
        );
        // Sempre un frammento con la stessa chiave: una nota che arriva non rimonta il messaggio
        return (
          <React.Fragment key={item.kind === 'task' ? `task:${item.block.taskId}` : item.message.id}>
            {item.kind !== 'task' && item.message.incognito_lost && (
              <p role="note" className="max-w-3xl mx-auto w-full text-center text-xs text-amber-300 border-y border-dashed border-border py-1.5">
                L'agente non ricorda più i messaggi qui sopra: la chat in incognito è scaduta o il servizio è ripartito.
              </p>
            )}
            {block}
            {notes.after.get(at)?.map((note) => (
              <CompactionNote key={`compaction:${note.id}`} note={note} />
            ))}
          </React.Fragment>
        );
      })}

      {notes.stray.map((note) => (
        <CompactionNote key={`compaction:${note.id}`} note={note} />
      ))}

      {onRemoveQueued && <QueuedMessages messages={queued} onRemove={onRemoveQueued} />}

      {/* Caricamento iniziale del thread, prima che arrivi qualsiasi messaggio */}
      {isLoading && messages.length === 0 && (
        <div className="flex gap-2.5 sm:gap-3 max-w-3xl mr-auto items-center">
          <div className="w-7 h-7 sm:w-8 sm:h-8 rounded-full bg-panel border border-border flex items-center justify-center text-accent-text animate-pulse">
            <Bot size={14} />
          </div>
          <div className="glass-card border border-border rounded-2xl rounded-tl-none px-3.5 py-2.5 sm:px-4 sm:py-3 text-xs">
            <ThinkingIndicator />
          </div>
        </div>
      )}
      </div>
    </section>

    {(jumpUp || (away && messages.length > 0)) && (
      <button
        type="button"
        onClick={jumpUp ? goToRequest : toBottom}
        className={`absolute bottom-3 left-1/2 -translate-x-1/2 z-10 flex items-center gap-1.5 min-h-10 rounded-full border px-4 text-xs font-medium whitespace-nowrap shadow-lg cursor-pointer ${
          needsAnswer || jumpUp ? `${STATUS_BUTTON.warning} border-transparent` : 'bg-panel border-border text-fg hover:border-accent'
        }`}
      >
        {jumpUp ? <ArrowUp size={14} aria-hidden="true" /> : <ArrowDown size={14} aria-hidden="true" />}
        {needsAnswer || jumpUp ? 'Serve una conferma' : 'Ultimi messaggi'}
      </button>
    )}
    </div>
  );
};
