// Le route `/v1/auth` (docs/users/U1_CONTRACT.md). La sessione è un cookie `HttpOnly`: la pagina non lo legge mai.
import { enter, leave, type Role } from './access';
import { errorCode, http } from './http';

export interface Me {
  /** Falso finché non esiste un utente. */
  login: boolean;
  session_id: string | null;
  user: { id: string; name: string } | null;
  /** L'id del ruolo (`admin`, `guest` o quello di un ruolo creato dall'amministratore); `null` finché non esiste un utente. */
  role: string | null;
}

/**
 * Che pagina tocca a una risposta di `/auth/me`: senza utente si è l'amministratore, e con un utente lo è solo il ruolo
 * `admin`. Ogni altro ruolo, anche uno che questa pagina non conosce, ha la pagina dell'utente.
 */
export const roleOf = (me: Me): Role => (me.login && me.role !== 'admin' ? 'guest' : 'admin');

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
export const GAME_NAME_MAX = 32;
/** Lettere, cifre e `_`, con il punto iniziale dei giocatori Bedrock (docs/users/U6_FIXED_ARGS_CONTRACT.md, 1). */
export const GAME_NAME_PATTERN = new RegExp(`^\\.?[A-Za-z0-9_]{1,${GAME_NAME_MAX}}$`);

export const getMe = () => http.get<Me>('/auth/me');

export async function login(name: string, password: string): Promise<void> {
  await http.post('/auth/login', { name, password });
  // Il ruolo si sa prima di scoprire ciò che sta sotto: un altro utente non deve vedere l'app rimasta dell'amministratore.
  // Se la domanda non riesce la rifà `AuthGate`, che intanto non mostra niente
  enter(await getMe().then(roleOf, () => null));
}

/** Il primo utente: da qui in poi la chiave dell'installazione non apre più niente. */
export async function setupLogin(name: string, password: string): Promise<void> {
  await http.post('/auth/setup', { name, password });
  enter('admin');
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

export interface Account {
  id: string;
  name: string;
  /** L'id del ruolo. */
  role: string;
  role_label: string;
  /** `null`: senza scadenza. */
  expires_at: string | null;
  expired: boolean;
  last_access_at: string | null;
  turns_today: number;
  /** Il suo Telegram è collegato. Manca su un server precedente. */
  telegram?: boolean;
  /** Il nome con cui sta nel gioco. Manca su un server precedente: nessuno. */
  game_name?: string | null;
}

export const listUsers = () => http.get<{ users: Account[] }>('/auth/users').then((r) => r.users);
/** Un utente con il ruolo `role` (mai `admin`); `days` `null` = senza scadenza. */
export const createUser = (name: string, password: string, days: number | null, role: string, gameName = '') =>
  http.post('/auth/users', { name, password, expires_in_days: days, role, ...(gameName && { game_name: gameName }) });
/** `null` lo toglie. */
export const setGameName = (id: string, name: string | null) =>
  http.put<{ user: Account }>(`/auth/users/${encodeURIComponent(id)}/game-name`, { game_name: name });
export const setUserRole = (id: string, role: string) => http.put<{ user: Account }>(`/auth/users/${encodeURIComponent(id)}/role`, { role });
export const setUserPassword = (id: string, password: string) =>
  http.post(`/auth/users/${encodeURIComponent(id)}/password`, { password });
export const deleteUser = (id: string) => http.delete(`/auth/users/${encodeURIComponent(id)}`);
export const unlinkUserTelegram = (id: string) => http.delete(`/auth/users/${encodeURIComponent(id)}/telegram`);
