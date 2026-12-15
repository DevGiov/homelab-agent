import React, { useId, useState } from 'react';
import { ChevronRight, Minimize2 } from 'lucide-react';
import type { CompactionNote as Note } from '../../api/threadContext';
import { clockOf } from '../../utils/contextUsage';

/**
 * Nota in chat di un ripiegamento (W23): "Conversazione riassunta: 34 messaggi", con l'ora, chiusa come i blocchi di
 * W18; si apre sul testo del riepilogo com'era in quel momento. Non è un messaggio: l'agente non la riceve.
 */
export const CompactionNote: React.FC<{ note: Note }> = ({ note }) => {
  const [open, setOpen] = useState(false);
  const bodyId = useId();
  const time = clockOf(note.at);
  return (
    <div className="max-w-3xl mx-auto w-full" data-testid="compaction-note" data-trigger={note.trigger}>
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        aria-controls={open ? bodyId : undefined}
        className="w-full flex items-center gap-2 rounded-lg border border-dashed border-border px-3 py-1.5 text-xs text-fg-muted hover:text-fg hover:border-accent/40 transition cursor-pointer"
      >
        <Minimize2 size={12} aria-hidden="true" className="shrink-0" />
        <span className="font-medium">
          Conversazione riassunta: {note.folded} {note.folded === 1 ? 'messaggio' : 'messaggi'}
        </span>
        {time && <span className="tabular-nums">· {time}</span>}
        <span className="hidden @sm/chat:inline">· {note.trigger === 'manual' ? 'a mano' : 'automatico'}</span>
        <ChevronRight size={12} aria-hidden="true" className={`ml-auto shrink-0 transition-transform ${open ? 'rotate-90' : ''}`} />
      </button>
      {open && (
        <p id={bodyId} className="mt-1 rounded-lg border border-border bg-panel/60 p-3 text-xs text-fg whitespace-pre-wrap">
          {note.summary}
        </p>
      )}
    </div>
  );
};
