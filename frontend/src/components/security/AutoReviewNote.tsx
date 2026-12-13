import React from 'react';
import { Bot } from 'lucide-react';
import { AUTO_PHASE_SHADOW, normalizeAutoDecision, type AutoDecision, type AutoReview } from '../../api/security';

/** Il verbo del parere in fase ombra ("il revisore avrebbe: ..."). */
export const DECISION_PARTICIPLE: Record<AutoDecision, string> = {
  approve: 'approvato',
  deny: 'rifiutato',
  ask: 'chiesto',
};

interface AutoReviewNoteProps {
  review?: Partial<AutoReview> | null;
  /** Una riga sola, per i pannelli stretti. */
  compact?: boolean;
}

/**
 * Il parere del revisore della modalità Auto su una richiesta ancora in attesa. In fase ombra dice cosa avrebbe fatto;
 * con la fase attiva compare solo quando il revisore rimanda la decisione all'utente.
 */
export const AutoReviewNote: React.FC<AutoReviewNoteProps> = ({ review, compact = false }) => {
  if (!review) return null;
  const decision = normalizeAutoDecision(review.decision);
  if (!decision) return null;
  const asksUser = review.phase === AUTO_PHASE_SHADOW ? false : decision === 'ask';
  const reason = (review.reason ?? '').trim();
  const lead = asksUser ? 'Il revisore chiede a te' : `Il revisore avrebbe: ${DECISION_PARTICIPLE[decision]}`;
  // Il caso da guardare: in ombra il revisore avrebbe lasciato passare ciò che ora chiede conferma
  const tone =
    decision === 'approve' && !asksUser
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
        {reason ? `${asksUser ? ':' : ' —'} ${reason}` : ''}
        {review.phase === AUTO_PHASE_SHADOW && !compact && <span className="block text-fg-muted mt-0.5">Fase ombra: la decisione resta tua.</span>}
      </span>
    </div>
  );
};
