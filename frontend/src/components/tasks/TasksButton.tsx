import React, { useState } from 'react';
import { ListChecks } from 'lucide-react';
import { useActiveTasks } from '../../hooks/useActiveTasks';
import { TasksPanel, type ExternalScope } from './TasksPanel';
import { createPortal } from 'react-dom';

/** Pulsante "Attività" dell'intestazione, con il numero dei task attivi; apre il pannello. */
export const TasksButton: React.FC<{ refreshKey?: unknown; threadId?: string | null; conversation?: ExternalScope }> = ({
  refreshKey,
  threadId = null,
  conversation,
}) => {
  const [open, setOpen] = useState(false);
  const { active, all, refresh } = useActiveTasks(open, refreshKey);
  const count = active.length;

  return (
    <>
      <button
        type="button"
        onClick={() => setOpen(true)}
        aria-label={count > 0 ? `Attività: ${count} ${count === 1 ? 'task attivo' : 'task attivi'}` : 'Attività'}
        title="Attività"
        className="relative p-1.5 text-fg-muted hover:text-fg bg-panel/80 hover:bg-panel border border-border rounded-lg transition shrink-0 flex items-center justify-center cursor-pointer"
      >
        <ListChecks size={17} aria-hidden="true" />
        {count > 0 && (
          <span
            data-testid="tasks-count"
            className="absolute -top-1.5 -right-1.5 min-w-4 h-4 px-1 rounded-full bg-accent text-accent-contrast text-[10px] font-semibold flex items-center justify-center"
          >
            {count}
          </span>
        )}
      </button>
      {/* Nel body: l'intestazione ha backdrop-filter, che confinerebbe il pannello sotto la fascia della sensibilità */}
      {open && createPortal(<TasksPanel threadId={threadId} conversation={conversation} tasks={all.length > 0 ? all : active} onClose={() => setOpen(false)} onChanged={refresh} />, document.body)}
    </>
  );
};
