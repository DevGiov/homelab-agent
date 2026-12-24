import React from 'react';
import type { FeedbackType } from '../../hooks/useFeedback';

/** L'esito di un'azione (`useFeedback`), in alto nel pannello che scorre: si vede anche in fondo a un elenco lungo. */
export const FeedbackLine: React.FC<{ feedback: { type: FeedbackType; text: string } | null }> = ({ feedback }) => {
  if (!feedback) return null;
  return (
    <div role={feedback.type === 'error' ? 'alert' : 'status'} className="sticky top-0 z-10 rounded-lg bg-panel">
      <p
        className={`p-2 rounded-lg text-xs border [overflow-wrap:anywhere] ${
          feedback.type === 'success' ? 'bg-emerald-950/40 border-emerald-800/60 text-emerald-300' : 'bg-rose-950/40 border-rose-800/60 text-rose-300'
        }`}
      >
        {feedback.text}
      </p>
    </div>
  );
};
