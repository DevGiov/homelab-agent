import React from 'react';
import type { UiList } from '../../api/ui';

/** `columns`: su un pannello le voci stanno su due colonne. */
export const ListBlock: React.FC<{ part: UiList; columns?: boolean }> = ({ part, columns }) => (
  <div data-ui="list">
    {part.heading && <div className="text-xs font-semibold text-fg mb-1">{part.heading}</div>}
    <ul className={`list-none p-0 m-0 ${columns ? 'grid grid-cols-2 gap-x-4' : ''}`}>
      {part.items.map((item, i) => (
        <li key={i} className="py-1 border-b border-border/60 last:border-b-0">
          <div className="flex justify-between gap-3">
            <span>{item.label}</span>
            {item.value && <span className="font-semibold tabular-nums text-right">{item.value}</span>}
          </div>
          {item.note && <div className="text-xs text-fg-muted">{item.note}</div>}
        </li>
      ))}
    </ul>
  </div>
);
