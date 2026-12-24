import React, { useId } from 'react';
import { Toggle } from '../Toggle';
import { MODE_HINTS, MODE_NAMES, type MemoryMode, type ModeFlags } from './memoryModes';

export interface MemoryControls extends ModeFlags {
  /** Gli interruttori fermi e, dove serve dirlo, perché (testo vuoto: lo dice già la riga «Incognito»). */
  locked: Partial<Record<MemoryMode, string>>;
  toggle: (mode: MemoryMode, on: boolean) => void;
}

const MODES: MemoryMode[] = ['isolated', 'clean', 'incognito'];

/** Il gruppo «Memoria della chat» nel pannello delle opzioni. */
export const MemorySwitches: React.FC<{ memory: MemoryControls }> = ({ memory }) => {
  const id = useId();
  return (
    <div role="group" aria-labelledby={`${id}-title`} className="stack-y-2">
      <div id={`${id}-title`} className="text-xs font-semibold text-fg-muted">Memoria della chat</div>
      {MODES.map((mode) => {
        const checked = memory[mode];
        const reason = memory.locked[mode];
        const disabled = reason !== undefined;
        return (
          <div key={mode} className="flex items-start justify-between gap-3">
            {/* Anche il testo è l'interruttore: il bersaglio al tocco è tutta la riga */}
            <label htmlFor={`${id}-${mode}`} className={`block min-w-0 flex-1 text-xs text-fg-muted ${disabled ? '' : 'cursor-pointer'}`}>
              <span className="block font-semibold">{MODE_NAMES[mode]}</span>
              <span id={`${id}-${mode}-hint`} className="block">{MODE_HINTS[mode]}</span>
              {reason && <span id={`${id}-${mode}-reason`} className="block italic">{reason}</span>}
            </label>
            <Toggle
              id={`${id}-${mode}`}
              label={MODE_NAMES[mode]}
              describedBy={reason ? `${id}-${mode}-hint ${id}-${mode}-reason` : `${id}-${mode}-hint`}
              checked={checked}
              disabled={disabled}
              onChange={(on) => memory.toggle(mode, on)}
            />
          </div>
        );
      })}
    </div>
  );
};
