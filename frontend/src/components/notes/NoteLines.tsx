import React from 'react';
import { X } from 'lucide-react';
import { touchButtonClass } from '../settings/touchStyles';

interface Props {
  notes: ReadonlyArray<{ id: string; text: string }>;
  /** Il nome dell'elenco, anche a voce. */
  label: string;
  /** Con questo ogni riga si può togliere. */
  onRemove?: (id: string) => void;
}

/** Gli appunti da cui nasce un progetto, uno per riga: sotto il modulo «Crea un progetto» e nella proposta. */
export const NoteLines: React.FC<Props> = ({ notes, label, onRemove }) => (
  <div className="stack-y-1">
    <p className="text-xs font-semibold text-fg">{label}</p>
    <ul aria-label={label} className="stack-y-1">
      {notes.map((note) => (
        <li key={note.id} className="flex items-start gap-2 min-w-0">
          <p className="flex-1 min-w-0 border-l-2 border-border pl-2 py-1 text-xs text-fg whitespace-pre-line line-clamp-3 [overflow-wrap:anywhere]">
            {note.text}
          </p>
          {onRemove && (
            <button type="button" onClick={() => onRemove(note.id)} className={`shrink-0 min-w-10 ${touchButtonClass}`} aria-label={`Togli dalla scelta: ${note.text.slice(0, 60)}`}>
              <X size={14} aria-hidden="true" />
            </button>
          )}
        </li>
      ))}
    </ul>
  </div>
);
