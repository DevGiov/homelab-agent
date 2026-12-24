import React from 'react';
import { activeModes, MODE_ICONS, modeSentence, type ModeFlags } from './memoryModes';

/** La riga sopra la chat con le modalità di memoria attive. */
export const MemoryBanner: React.FC<{ modes: ModeFlags }> = ({ modes }) => {
  const sentence = modeSentence(modes);
  if (!sentence) return null;
  return (
    <div
      data-testid="memory-banner"
      className="bg-purple-950/70 border-b border-purple-800/50 backdrop-blur-md px-3 sm:px-6 py-1.5 flex items-center gap-2 text-xs text-purple-200 z-20 shrink-0 min-w-0"
    >
      {activeModes(modes).map((mode) => {
        const Icon = MODE_ICONS[mode];
        return <Icon key={mode} size={13} aria-hidden="true" className="text-purple-400 shrink-0" />;
      })}
      <span className="truncate" title={sentence}>{sentence}</span>
    </div>
  );
};
