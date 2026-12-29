import React from 'react';
import type { UiProgress } from '../../api/ui';
import { formatValue } from '../../utils/chartGeometry';
import { TONE_BAR, TONE_NAME } from './tones';

export const ProgressBar: React.FC<{ part: UiProgress }> = ({ part }) => {
  const tone = part.tone ?? 'neutral';
  const percent = Math.min(100, Math.max(0, (part.value / part.max) * 100));
  const unit = part.unit ?? '';
  const read = `${formatValue(part.value, unit)} su ${formatValue(part.max, unit)}`;
  return (
    <div data-ui="progress" data-tone={tone}>
      <div className="flex justify-between gap-2 text-xs mb-1">
        <span className="text-fg-muted">{part.label}</span>
        <span className="tabular-nums text-fg">
          {read}
          {TONE_NAME[tone] && <span className="sr-only"> ({TONE_NAME[tone]})</span>}
        </span>
      </div>
      <div
        role="progressbar"
        aria-label={part.label}
        aria-valuemin={0}
        aria-valuemax={part.max}
        aria-valuenow={Math.min(part.max, Math.max(0, part.value))}
        aria-valuetext={read}
        className="h-2 rounded-full bg-border overflow-hidden"
      >
        <div className={`h-full rounded-full ${TONE_BAR[tone]}`} style={{ width: `${percent}%` }} />
      </div>
    </div>
  );
};
