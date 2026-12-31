// La revisione di sé (backend: docs/review/REVIEW_DESIGN.md, sezione 4): l'assistente rilegge le conversazioni e propone
// correzioni, che arrivano tra le proposte.
import { http } from './http';

export interface ReviewStatus {
  /** La revisione settimanale. */
  enabled: boolean;
  running: boolean;
  /** I campi qui sotto sono dell'ultimo giro finito; `last_run` è null se non ce n'è ancora uno. */
  last_run: string | null;
  conversations: number;
  /** I problemi trovati che non sono ancora in una proposta. */
  problems: number;
  failed: boolean;
}

export function getReview(): Promise<ReviewStatus> {
  return http.get('/review');
}

/** Un giro subito, senza accendere quello settimanale. `reason: 'running'`: ce n'è già uno. */
export function startReview(): Promise<{ started: boolean; reason?: 'running' }> {
  return http.post('/review');
}

export function changeReview(enabled: boolean): Promise<ReviewStatus> {
  return http.put('/review', { enabled });
}
