import React from 'react';
import type { UiNumber } from '../../api/ui';
import { TONE_NAME, TONE_TEXT } from './tones';

export const NumberTile: React.FC<{ part: UiNumber }> = ({ part }) => {
  const tone = part.tone ?? 'neutral';
  return (
    <div className="rounded-xl border border-border bg-panel/60 px-3 py-2 min-w-0" data-ui="number" data-tone={tone}>
      <div className="text-xs text-fg-muted">{part.label}</div>
      <div className={`text-2xl font-semibold tabular-nums ${TONE_TEXT[tone]}`}>
        {part.value}
        {part.unit && <span className="ml-1 text-sm font-normal text-fg-muted">{part.unit}</span>}
        {TONE_NAME[tone] && <span className="sr-only"> ({TONE_NAME[tone]})</span>}
      </div>
      {part.note && <div className="text-xs text-fg-muted">{part.note}</div>}
    </div>
  );
};
