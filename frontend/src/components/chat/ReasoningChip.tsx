import React, { useState } from 'react';
import { Brain } from 'lucide-react';
import { reasoningLabel, reasoningRows, shortReasoningLabel, type ReasoningUsed } from '../../utils/reasoning';

/** Chip con il livello di ragionamento usato; toccato, apre i dettagli sotto la riga del messaggio. */
export const ReasoningChip: React.FC<{ used?: ReasoningUsed }> = ({ used }) => {
  const [open, setOpen] = useState(false);
  const label = reasoningLabel(used);
  if (!used || !label) return null;

  return (
    <>
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        aria-label={label.startsWith('Ragionamento') ? label : `Ragionamento: ${label}`}
        className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-xs bg-panel border border-border text-fg-muted hover:text-fg hover:border-accent transition cursor-pointer"
        title="Come ha ragionato il modello"
      >
        <Brain size={10} className="text-accent-text shrink-0" aria-hidden="true" />
        <span className="sm:hidden">{shortReasoningLabel(label)}</span>
        <span className="hidden sm:inline">{label}</span>
      </button>
      {open && (
        // In fondo alla riga qualunque sia il suo posto: non sposta gli altri badge
        <dl
          aria-label="Dettagli del ragionamento"
          className="order-last basis-full grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-0.5 rounded-lg border border-border bg-panel px-2.5 py-1.5 text-xs"
        >
          {reasoningRows(used).map(([term, value]) => (
            <React.Fragment key={term}>
              <dt className="text-fg-muted">{term}</dt>
              <dd className="text-fg">{value}</dd>
            </React.Fragment>
          ))}
        </dl>
      )}
    </>
  );
};
