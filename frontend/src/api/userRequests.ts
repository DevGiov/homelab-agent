// Le richieste degli utenti all'amministratore (docs/users/U4_ROLES_CONTRACT.md, 3 e 4).
import { http } from './http';

export type RequestStatus = 'pending' | 'running' | 'done' | 'failed' | 'denied' | 'expired';

export const REQUEST_STATUS_LABELS: Record<RequestStatus, string> = {
  pending: 'In attesa',
  running: 'In esecuzione',
  done: 'Fatta',
  failed: 'Non riuscita',
  denied: 'Rifiutata',
  expired: 'Scaduta',
};

export interface UserRequest {
  id: string;
  user_name: string;
  role_label: string;
  tool: string;
  question: string;
  /** Scritto da un altro: testo semplice, mai Markdown. Fino a 4000 caratteri, mai tagliato. */
  detail: string;
  /** Da leggere prima di approvare; testo semplice. */
  warning: string | null;
  status: RequestStatus;
  outcome: string | null;
  created_at: string;
  expires_at: string;
  decided_at: string | null;
}

/** Le nuove prima; con `all` anche quelle chiuse. */
export const listUserRequests = (all: boolean) =>
  http.get<{ requests: UserRequest[] }>('/user-requests', { all }).then((r) => r.requests);
export const decideUserRequest = (id: string, decision: 'approve' | 'deny') =>
  http.post<{ request: UserRequest }>(`/user-requests/${encodeURIComponent(id)}/${decision}`);
