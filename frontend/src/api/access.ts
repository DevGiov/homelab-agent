// Lo stato dell'accesso di questa pagina (docs/users/U1_CONTRACT.md): se l'installazione ha un utente, e se ora si deve
// entrare. Lo cambia il client HTTP (config.json, 401) e il login; l'interfaccia lo legge con `useAccess`.

/**
 * Che pagina tocca a chi è entrato: l'app (`admin`) o la pagina dell'utente (`guest`, per ogni ruolo che non è
 * l'amministratore). Il backend decide comunque lui cosa può fare.
 */
export type Role = 'admin' | 'guest';

/** La chiave scritta a mano nelle impostazioni, finché non c'è un login. */
export const API_KEY_STORAGE = 'main_agent_api_key';

export interface Access {
  /** Esiste un utente: vale il cookie, la chiave non si manda più. */
  login: boolean;
  /** Si deve entrare: la pagina di login è mostrata. */
  locked: boolean;
  /** La sessione è finita con l'app aperta: la pagina di login la copre senza smontarla. */
  covering: boolean;
  /** Quante volte si è rientrati in un'app rimasta montata: chi ha dati da rileggere lo ascolta. */
  restored: number;
  /** Il ruolo di chi è entrato; `null` finché non si è chiesto. */
  role: Role | null;
  /** /config.json ha risposto (o non c'è niente da aspettare): prima non si sa se serve un accesso. */
  configured: boolean;
}

const START: Access = { login: false, locked: false, covering: false, restored: 0, role: null, configured: true };

let state = START;
// L'app ha già avuto risposta a una richiesta protetta: finché no, sotto il login non c'è niente da conservare
let used = false;
let session = 0;
const listeners = new Set<() => void>();

function set(next: Partial<Access>): void {
  if (Object.entries(next).every(([key, value]) => state[key as keyof Access] === value)) return;
  state = { ...state, ...next };
  listeners.forEach((listener) => listener());
}

export const getAccess = (): Access => state;

export function subscribeAccess(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/** Cambia a ogni cookie nuovo: una richiesta partita prima, e rifiutata dopo, si ripete invece di richiudere la porta. */
export const sessionNumber = (): number => session;

/** All'avvio della pagina. */
export function resetAccess(): void {
  used = false;
  session = 0;
  set(START);
}

/** Con un utente la chiave salvata non serve più a niente: la si dimentica. */
export function setLogin(login: boolean): void {
  if (login) localStorage.removeItem(API_KEY_STORAGE);
  // Un'app già in uso senza utente era dell'amministratore: resta montata mentre nasce il primo accesso
  set(login ? { login, ...(used && state.role === null && { role: 'admin' }) } : { login, locked: false, covering: false });
}

export const setConfigured = (configured: boolean): void => set({ configured });

export const setRole = (role: Role): void => set({ role });

/** Il cookie ora è di un altro: ciò che è montato non è suo, e si richiede chi è. */
export function recheckRole(): void {
  used = false;
  set({ login: true, role: null });
}

export function markUsed(): void {
  if (!state.locked) used = true;
}

/** Serve il login: mai entrato, o sessione finita. */
export function lock(): void {
  setLogin(true);
  if (!state.locked) set({ locked: true, covering: used, ...(!used && { role: null }) });
}

/** Il backend ha appena dato un cookie: login, primo utente creato, password cambiata. `role`: di chi è, se è cambiato. */
export function enter(role: Role | null = state.role): void {
  session += 1;
  // Entra un altro, o non si sa ancora chi: ciò che era aperto non resta sotto
  if (role === null || role !== state.role) used = false;
  // Insieme al resto: tra una riga e l'altra non deve esserci un'app con il ruolo di prima
  set({ role });
  setLogin(true);
  set({ locked: false, covering: false, restored: state.covering && used ? state.restored + 1 : state.restored });
}

/** «Esci», chiesto dall'utente: ciò che l'app mostrava non resta sotto la pagina di login. */
export function leave(): void {
  used = false;
  setLogin(true);
  set({ locked: true, covering: false, role: null });
}
