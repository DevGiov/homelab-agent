import React, { useMemo } from 'react';
import { parseChartSpec } from '../../utils/chartSpec';
import { AnswerChart } from './AnswerChart';

/** Il blocco `chart`: valida il JSON e disegna; se non è valido mostra il blocco di codice com'è (`source`) con una nota. */
const ChartBlock: React.FC<{ code: string; source: React.ReactNode }> = ({ code, source }) => {
  const parsed = useMemo(() => parseChartSpec(code), [code]);
  if (!parsed.ok) {
    return (
      <div>
        {source}
        <p className="-mt-1 mb-2 text-xs text-fg-muted" role="note">
          Grafico non valido ({parsed.error}): ecco il codice.
        </p>
      </div>
    );
  }
  return <AnswerChart spec={parsed.spec} notes={parsed.notes} />;
};

export default ChartBlock;
