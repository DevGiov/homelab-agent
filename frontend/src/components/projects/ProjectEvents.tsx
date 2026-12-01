import React from 'react';
import type { ProjectEvent } from '../../api/projects';
import { describeEvent, formatDateTime } from '../../utils/projectLabels';

/** Gli ultimi eventi del progetto, i più recenti per primi, in una lista compatta. */
export const ProjectEvents: React.FC<{ events: ProjectEvent[] }> = ({ events }) => {
  const sorted = [...events].sort((a, b) => b.ts.localeCompare(a.ts));
  return (
    <section aria-label="Eventi del progetto" className="stack-y-2">
      <h3 className="text-xs font-semibold text-fg-muted uppercase tracking-wide">Eventi</h3>
      {sorted.length === 0 ? (
        <p className="text-xs text-fg-muted">Nessun evento.</p>
      ) : (
        <ul className="stack-y-1 text-xs">
          {sorted.map((e, i) => (
            <li key={e.id ?? `${e.ts}-${i}`} className="flex flex-wrap gap-x-2 text-fg-muted">
              <time dateTime={e.ts} className="shrink-0">
                {formatDateTime(e.ts)}
              </time>
              <span className="text-fg [overflow-wrap:anywhere]">{describeEvent(e)}</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
};
