import React from 'react';
import { Check } from 'lucide-react';
import type { UiChoice } from '../../api/ui';

interface ChoiceBlockProps {
  part: UiChoice;
  /** L'opzione già scelta. */
  chosen?: string;
  /** Assente: i pulsanti sono spenti (scelta fatta, conversazione andata avanti, anteprima). */
  onChoose?: (option: { id: string; label: string }) => void;
}

export const ChoiceBlock: React.FC<ChoiceBlockProps> = ({ part, chosen, onChoose }) => (
  <div data-ui="choice">
    {part.question && <p className="mb-1.5 font-semibold">{part.question}</p>}
    <div role="group" aria-label={part.question ?? 'Scelte'} className="flex flex-wrap gap-2">
      {part.options.map((option) => {
        const picked = chosen === option.id;
        return (
          <button
            key={option.id}
            type="button"
            disabled={!onChoose}
            aria-pressed={picked}
            onClick={() => onChoose?.(option)}
            className={`inline-flex items-center gap-1.5 min-h-9 px-3 rounded-xl border transition enabled:cursor-pointer ${
              picked
                ? 'border-accent bg-accent-subtle text-accent-text font-semibold'
                : 'border-border bg-panel text-fg enabled:hover:border-accent disabled:opacity-60'
            }`}
          >
            {picked && <Check size={14} aria-hidden="true" />}
            {option.label}
          </button>
        );
      })}
    </div>
  </div>
);
