// Le route `/v1/auth` (docs/users/U1_CONTRACT.md). La sessione è un cookie `HttpOnly`: la pagina non lo legge mai.
import { enter, leave } from './access';
import { errorCode, http } from './http';

export interface Me {
  /** Falso finché non esiste un utente. */
  login: boolean;
  session_id: string | null;
  user: { id: string; name: string } | null;
}

export interface Session {
  id: string;
  /** Lo user agent del browser. */
  client: string;
  created_at: string;
  last_used_at: string;
  current: boolean;
}

export interface AccessKey {
  id: string;
  name: string;
  created_at: string;
  last_used_at: string | null;
}

/** La chiave appena creata: `value` non si può più rileggere. */
export interface NewKey {
  key: AccessKey;
  value: string;
}

export const PASSWORD_MIN = 10;
export const PASSWORD_MAX = 200;
export const NAME_MAX = 60;

export const getMe = () => http.get<Me>('/auth/me');

export async function login(name: string, password: string): Promise<void> {
  await http.post('/auth/login', { name, password });
  enter();
}

/** Il primo utente: da qui in poi la chiave dell'installazione non apre più niente. */
export async function setupLogin(name: string, password: string): Promise<void> {
  await http.post('/auth/setup', { name, password });
  enter();
}

export async function logout(): Promise<void> {
  try {
    await http.post('/auth/logout');
  } catch (err) {
    // La sessione era già finita: si è comunque fuori
    if (errorCode(err) !== 'login_required') throw err;
  }
  leave();
}

/** Chiude le altre sessioni e rinnova il cookie di questa; con `revokeKeys` cancella anche le chiavi con nome. */
export async function changePassword(current: string, next: string, revokeKeys = false): Promise<void> {
  await http.post('/auth/password', { current, new: next, ...(revokeKeys && { revoke_keys: true }) });
  // Il cookie è nuovo: ciò che era partito con quello di prima si ripete
  enter();
}

export const listSessions = () => http.get<{ sessions: Session[] }>('/auth/sessions').then((r) => r.sessions);
export const closeSession = (id: string) => http.delete(`/auth/sessions/${encodeURIComponent(id)}`);
export const closeOtherSessions = () => http.delete('/auth/sessions');

export const listKeys = () => http.get<{ keys: AccessKey[] }>('/auth/keys').then((r) => r.keys);
export const createKey = (name: string) => http.post<NewKey>('/auth/keys', { name });
export const revokeKey = (id: string) => http.delete(`/auth/keys/${encodeURIComponent(id)}`);
