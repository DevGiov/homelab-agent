import React, { lazy, useMemo } from 'react';
import type { UiChart as Chart } from '../../api/ui';
import { chartSpecOf } from '../../utils/uiBlocks';
import { LazyBoundary } from '../LazyBoundary';

// Lo stesso grafico dei blocchi `chart` delle risposte, caricato quando serve
const AnswerChart = lazy(() => import('../charts/AnswerChart').then((m) => ({ default: m.AnswerChart })));

export const UiChart: React.FC<{ part: Chart }> = ({ part }) => {
  const drawn = useMemo(() => chartSpecOf(part), [part]);
  if (!drawn) return <p className="text-xs text-fg-muted">{part.label}: nessun valore da disegnare.</p>;
  return (
    <div data-ui="chart" className="min-w-0">
      <LazyBoundary title="Grafico" fallback={<p className="text-xs text-fg-muted">{part.label}</p>}>
        <AnswerChart spec={drawn.spec} notes={drawn.notes} />
      </LazyBoundary>
    </div>
  );
};
