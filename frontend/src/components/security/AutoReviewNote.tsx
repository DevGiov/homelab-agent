import React from 'react';
import { Bot } from 'lucide-react';
import { AUTO_PHASE_SHADOW, normalizeAutoDecision, type AutoReview } from '../../api/security';
import { DECISION_PARTICIPLE } from './autoText';

interface AutoReviewNoteProps {
  review?: Partial<AutoReview> | null;
  /** Una riga sola, per i pannelli stretti. */
  compact?: boolean;
}

/**
 * Il parere del revisore della modalità Auto su una richiesta ancora in attesa. In fase ombra dice cosa avrebbe fatto;
 * con la fase attiva perché la decisione è dell'utente: il revisore chiede, o ha fermato l'azione.
 */
export const AutoReviewNote: React.FC<AutoReviewNoteProps> = ({ review, compact = false }) => {
  if (!review) return null;
  const decision = normalizeAutoDecision(review.decision);
  if (!decision) return null;
  const observing = review.phase === AUTO_PHASE_SHADOW;
  const stopped = !observing && decision === 'deny';
  const reason = (review.reason ?? '').trim();
  const lead = observing ? `Il revisore avrebbe: ${DECISION_PARTICIPLE[decision]}` : stopped ? "Il revisore l'ha fermata" : 'Il revisore chiede a te';
  // Il caso da guardare: in ombra il revisore avrebbe lasciato passare ciò che ora chiede conferma
  const tone =
    observing && decision === 'approve'
      ? 'border-sky-500/30 bg-sky-500/10 text-sky-200'
      : decision === 'deny'
        ? 'border-rose-500/30 bg-rose-500/10 text-rose-200'
        : 'border-border bg-panel/60 text-fg';
  return (
    <div
      data-testid="auto-review"
      className={`flex items-start gap-2 rounded-lg border text-xs ${compact ? 'px-2 py-1' : 'p-2.5'} ${tone}`}
    >
      <Bot size={compact ? 12 : 15} className="shrink-0 mt-0.5" aria-hidden="true" />
      <span className="min-w-0 break-words">
        <strong>{lead}</strong>
        {reason ? `${observing ? ' —' : ':'} ${reason}` : ''}
        {observing && !compact && <span className="block text-fg-muted mt-0.5">Fase ombra: la decisione resta tua.</span>}
        {stopped && !compact && <span className="block text-fg-muted mt-0.5">Puoi approvarla comunque.</span>}
      </span>
    </div>
  );
};
