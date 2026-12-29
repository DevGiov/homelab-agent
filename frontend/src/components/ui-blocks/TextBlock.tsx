import React from 'react';
import type { UiText } from '../../api/ui';

/** Testo com'è: il contratto non ammette Markdown. */
export const TextBlock: React.FC<{ part: UiText }> = ({ part }) => (
  <div data-ui="text">
    {part.heading && <div className="text-xs font-semibold text-fg">{part.heading}</div>}
    <p className="whitespace-pre-wrap">{part.text}</p>
  </div>
);
