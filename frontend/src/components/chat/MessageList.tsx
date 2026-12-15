import React, { useEffect, useMemo, useRef } from 'react';
import { Bot, Sparkles } from 'lucide-react';
import type { AgentMode, FormattedMessage } from '../../api/chat';
import type { ModelRef } from '../../api/providers';
import type { TaskSummary } from '../../api/tasks';
import type { ModelCatalog } from '../../hooks/useModelCatalog';
import type { QueuedMessage } from '../../hooks/useTurnQueue';
import type { CompactionNote as Note } from '../../api/threadContext';
import { ChatMessage, type MessageActions } from './ChatMessage';
import { CompactionNote } from './CompactionNote';
import { QueuedMessages } from './QueuedMessages';
import { TaskBlock } from './TaskBlock';
import { ThinkingIndicator } from './ThinkingIndicator';
import { groupTaskMessages } from '../../utils/taskBlocks';
import { placeCompactions } from '../../utils/compactionPlacement';
import { scrollBehavior } from '../../utils/motion';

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
  /** Cambia quando la vista va riportata in fondo oltre ai nuovi messaggi (es. immagini allegate). */
  scrollKey?: unknown;
  /** Messaggi in coda, mostrati dopo la conversazione. */
  queued?: QueuedMessage[];
  onRemoveQueued?: (queueId: string) => void;
  /** I ripiegamenti nel riassunto (W23): ognuno si mostra subito dopo il messaggio che era l'ultimo in quel momento. */
  compactions?: Note[];
}

const EmptyState = () => (
  <div className="h-full flex flex-col items-center justify-center text-center p-6 text-fg-muted stack-y-4">
    <div className="w-12 h-12 sm:w-14 sm:h-14 rounded-2xl glass-card border border-border flex items-center justify-center text-accent-text shadow-lg shadow-accent/10">
      <Sparkles size={24} />
    </div>
    <div className="max-w-md stack-y-1">
      <h3 className="text-fg font-semibold text-sm">L'agente è pronto</h3>
      <p className="text-xs text-fg-muted leading-relaxed">
        Scrivi un prompt per parlare con l'agente. Le modalità sono <span className="text-accent-text font-mono">chat</span>,{' '}
        <span className="text-accent-text font-mono">ask</span>, <span className="text-accent-text font-mono">act</span> e{' '}
        <span className="text-accent-text font-mono">plan</span>.
      </p>
    </div>
  </div>
);

export const MessageList: React.FC<MessageListProps> = ({
  messages,
  taskSummaries,
  threadId,
  isLoading,
  isPaused,
  actions,
  models,
  editDefaults,
  scrollKey,
  queued = [],
  onRemoveQueued,
  compactions = [],
}) => {
  const endRef = useRef<HTMLDivElement>(null);
  const items = useMemo(() => groupTaskMessages(messages, taskSummaries), [messages, taskSummaries]);

  const notes = useMemo(() => placeCompactions(messages, items, compactions), [messages, items, compactions]);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: scrollBehavior() });
  }, [messages, isLoading, scrollKey, queued.length, compactions.length]);

  return (
    // Regione con focus: chi usa la tastiera può scorrere i messaggi anche quando non contengono controlli
    <section
      aria-label="Messaggi"
      tabIndex={0}
      className="flex-1 overflow-y-auto px-3 sm:px-6 py-4 sm:py-6 stack-y-4 sm:stack-y-6 focus-visible:outline-offset-[-2px]"
    >
      {messages.length === 0 && queued.length === 0 && !isLoading && <EmptyState />}

      {items.map((item, at) => {
        const block =
        item.kind === 'task' ? (
          <TaskBlock
            key={`task:${item.block.taskId}`}
            block={item.block}
            threadId={threadId}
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
            threadId={threadId}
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
      <div ref={endRef} />
    </section>
  );
};
