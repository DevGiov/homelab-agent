import type { AutoDecision } from '../../api/security';

/** Il verbo di una decisione del revisore ("il revisore avrebbe: approvato"). */
export const DECISION_PARTICIPLE: Record<AutoDecision, string> = {
  approve: 'approvato',
  deny: 'rifiutato',
  ask: 'chiesto',
};
