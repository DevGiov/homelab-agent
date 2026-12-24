import React from 'react';
import { ConfirmDialog } from '../../ConfirmDialog';
import { useConfirm } from '../../../hooks/useConfirm';
import { useFeedback } from '../../../hooks/useFeedback';
import { LimitsCard } from './LimitsCard';
import { SystemCard } from './SystemCard';

/** Scheda "Agente": i limiti dell'agent loop e il watchdog dei modelli (sezione `agent`), le metriche e le automazioni
 * programmate (sezione `system`). */
export const AgentTab: React.FC = () => {
  const { feedback, notify } = useFeedback();
  const { confirm, dialog } = useConfirm();

  return (
    <div className="stack-y-3">
      <ConfirmDialog {...dialog} />
      <p className="text-xs text-fg-muted leading-relaxed">
        Come lavora l'agente e cosa fa il servizio da solo. I valori vengono dal <code>.env</code> finché non li cambi qui; valgono subito.
      </p>

      {feedback && (
        <div
          role={feedback.type === 'error' ? 'alert' : 'status'}
          className={`p-2 rounded-lg text-xs border break-words ${
            feedback.type === 'success' ? 'bg-emerald-950/40 border-emerald-800/60 text-emerald-300' : 'bg-rose-950/40 border-rose-800/60 text-rose-300'
          }`}
        >
          {feedback.text}
        </div>
      )}

      <LimitsCard notify={notify} confirm={confirm} />
      <SystemCard notify={notify} confirm={confirm} />
    </div>
  );
};
