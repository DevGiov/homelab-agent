// Client HTTP comune su fetch: base URL, accesso (API key o cookie di sessione), timeout ed errori del backend come ApiError.
import { API_KEY_STORAGE, getAccess, lock, markUsed, resetAccess, sessionNumber, recheckRole, setConfigured, setLogin } from './access';

export const API_BASE: string = import.meta.env.VITE_API_BASE || '/v1';

const REQUEST_TIMEOUT_MS = 120_000;

// Chiave iniettata a runtime da /config.json (generato dall'entrypoint Docker)
let configApiKey = '';

/** Oltre questo tempo le chiamate non aspettano più /config.json: se il backend le rifiuta, `fetchWithKey` lo rilegge. */
export const CONFIG_TIMEOUT_MS = 3000;

// Le chiamate API aspettano la configurazione; il render no
let configReady: Promise<void> = Promise.resolve();
let rereading: Promise<void> | null = null;

async function loadApiConfig(): Promise<void> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), CONFIG_TIMEOUT_MS);
  try {
    const res = await fetch('/config.json', { cache: 'no-store', signal: controller.signal });
    if (res.ok) {
      // `{apiKey}` finché non esiste un utente, poi `{login: true}` (docs/users/U1_CONTRACT.md)
      const cfg = await res.json();
      if (cfg.login === true) {
        configApiKey = '';
        setLogin(true);
      } else if (typeof cfg.apiKey === 'string') {
        if (cfg.apiKey) configApiKey = cfg.apiKey;
        setLogin(false);
      }
    }
  } catch {
    // In dev (Vite) /config.json non esiste; su una rete lenta il tempo scade
  } finally {
    clearTimeout(timer);
  }
}

/**
 * Carica la API key, o la notizia che serve il login, da /config.json (servito da nginx a runtime). Va avviata una volta
 * all'avvio, senza aspettarla prima del primo render: ogni chiamata del client HTTP ne aspetta l'esito (al massimo
 * `CONFIG_TIMEOUT_MS`). In dev senza Docker il file non esiste.
 */
export function initApiConfig(): Promise<void> {
  resetAccess();
  configApiKey = '';
  setConfigured(false);
  configReady = loadApiConfig().finally(() => setConfigured(true));
  return configReady;
}

/** Una lettura sola anche se più richieste insieme hanno trovato la porta chiusa. */
function rereadApiConfig(): Promise<void> {
  rereading ??= loadApiConfig().finally(() => {
    rereading = null;
  });
  return rereading;
}

/** La chiave da mandare: nessuna quando c'è il login. */
export function getApiKey(): string {
  return getAccess().login ? '' : localStorage.getItem(API_KEY_STORAGE) || configApiKey;
}

export function setApiKey(key: string): void {
  localStorage.setItem(API_KEY_STORAGE, key.trim());
}

type KeyedInit = Omit<RequestInit, 'headers'> & { headers?: Record<string, string> };

/** Il `detail.code` di una risposta di errore, lasciando il corpo a chi chiama. */
async function responseCode(res: Response): Promise<string | null> {
  try {
    const code = (await res.clone().json())?.detail?.code;
    return typeof code === 'string' ? code : null;
  } catch {
    return null;
  }
}

// Rispondono anche senza accesso: una loro risposta non dice che l'app sia stata usata
const OPEN_PATHS = [`${API_BASE}/health`, `${API_BASE}/auth/`];

/**
 * `fetch` verso il backend, con la chiave o, col login, col solo cookie. Un 401 fa rileggere /config.json e, se la chiave
 * è cambiata, ripete la richiesta una volta (il backend non l'ha eseguita). Un telefono appena risvegliato può metterci
 * più di `CONFIG_TIMEOUT_MS` a ritrovare la rete: senza, la pagina resterebbe senza chiave fino alla ricarica.
 * `login_required` porta alla pagina di login; `wrong_credentials` (password sbagliata) torna a chi ha chiamato.
 */
export async function fetchWithKey(url: string, { headers, ...init }: KeyedInit = {}): Promise<Response> {
  await configReady;
  const send = (key: string) =>
    fetch(url, { ...init, credentials: 'same-origin', headers: key ? { ...headers, 'X-API-Key': key } : { ...headers } });
  const done = async (res: Response) => {
    // Il cookie ora è di un altro utente (entrato da un'altra scheda): si richiede chi è
    if (res.status === 403 && (await responseCode(res)) === 'not_allowed') recheckRole();
    if (res.ok && !OPEN_PATHS.some((path) => url.startsWith(path))) markUsed();
    return res;
  };
  const session = sessionNumber();
  const key = getApiKey();
  let res = await send(key);
  if (res.status !== 401) return done(res);
  let code = await responseCode(res);
  // La password sbagliata non è una sessione finita: niente da rileggere, e ripetere conterebbe un altro tentativo
  if (code === 'wrong_credentials') return res;
  if (code === 'login_required') setLogin(true);
  else if (getApiKey() === key) await rereadApiConfig();
  // La chiave è cambiata (ruotata, o tolta dal login), o nel frattempo è arrivato un cookie nuovo
  if (getApiKey() !== key || sessionNumber() !== session) {
    res = await send(getApiKey());
    if (res.status !== 401) return done(res);
    code = await responseCode(res);
  }
  if (code === 'login_required') lock();
  return res;
}

/** Errore del backend: `message` è già il dettaglio leggibile (FastAPI `detail`, compresi i 422 di Pydantic). */
export class ApiError extends Error {
  readonly status: number;
  readonly detail: unknown;
  /** I secondi di `Retry-After`, quando il backend li dà (429). */
  readonly retryAfter: number | null;

  constructor(status: number, detail: unknown, message: string, retryAfter: number | null = null) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.detail = detail;
    this.retryAfter = retryAfter;
  }
}

/** Testo leggibile da un `detail` di FastAPI: stringa, oggetto o lista di errori di validazione `{ loc, msg }`. */
export function formatDetail(detail: unknown): string | null {
  if (typeof detail === 'string') return detail.trim() || null;

  if (Array.isArray(detail)) {
    const formatted = detail
      .map((item) => {
        if (!item || typeof item !== 'object') return String(item);
        const loc = Array.isArray(item.loc) ? item.loc.filter((part: unknown) => part !== 'body').join('.') : '';
        const msg = item.msg || item.message || JSON.stringify(item);
        return loc ? `${loc}: ${msg}` : msg;
      })
      .filter(Boolean)
      .join('; ');
    return formatted || null;
  }

  if (detail && typeof detail === 'object') {
    const obj = detail as Record<string, unknown>;
    const text = obj.msg ?? obj.message ?? obj.error;
    return text ? String(text) : JSON.stringify(detail);
  }

  return null;
}

/** Il codice dell'errore (`detail.code`) di una risposta del backend, se c'è. */
export function errorCode(err: unknown): string | null {
  if (!(err instanceof ApiError) || !err.detail || typeof err.detail !== 'object') return null;
  const code = (err.detail as { code?: unknown }).code;
  return typeof code === 'string' ? code : null;
}

export async function errorFromResponse(res: Response): Promise<ApiError> {
  const text = await res.text().catch(() => '');
  let detail: unknown = null;
  try {
    detail = JSON.parse(text)?.detail ?? null;
  } catch {
    // corpo non JSON (es. pagina di errore di nginx)
  }

  let message = formatDetail(detail);
  if (!message && res.status === 413) {
    message = 'Richiesta troppo grande per il server (HTTP 413). Riduci la risoluzione delle immagini o invia meno file.';
  }
  if (!message && text && text.length < 300 && !text.trimStart().startsWith('<')) message = text;
  const wait = Number(res.headers.get('Retry-After'));
  return new ApiError(res.status, detail, message || `HTTP ${res.status}`, wait > 0 ? Math.ceil(wait) : null);
}

export type QueryParams = Record<string, string | number | boolean | null | undefined>;

/** URL del backend; i parametri `null`/`undefined` vengono omessi. */
export function apiUrl(path: string, params?: QueryParams): string {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params ?? {})) {
    if (value !== undefined && value !== null) query.set(key, String(value));
  }
  const qs = query.toString();
  return `${API_BASE}${path}${qs ? `?${qs}` : ''}`;
}

/** GET di un file (un'immagine, per esempio) con la chiave: l'errore del backend come ApiError. */
export async function getBlob(path: string, params?: QueryParams): Promise<Blob> {
  const res = await fetchWithKey(apiUrl(path, params));
  if (!res.ok) throw await errorFromResponse(res);
  return res.blob();
}

/** POST con la risposta in streaming: senza tempo massimo, la chiude chi chiama con `signal`. */
export async function postStream(path: string, body: unknown, signal: AbortSignal): Promise<Response> {
  const res = await fetchWithKey(apiUrl(path), {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    signal,
  });
  if (!res.ok) throw await errorFromResponse(res);
  return res;
}

/**
 * Un WebSocket del backend, con la chiave (vuota col login) da mettere nel primo messaggio: il browser non può mandarla in
 * un'intestazione.
 */
export async function openSocket(path: string): Promise<{ socket: WebSocket; apiKey: string }> {
  await configReady;
  // Col login la chiave è vuota: al posto suo vale il cookie, che il browser manda da solo
  if (!getApiKey() && !getAccess().login) await rereadApiConfig();
  const url = new URL(apiUrl(path), window.location.href);
  url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
  return { socket: new WebSocket(url), apiKey: getApiKey() };
}

async function request<T>(method: string, path: string, body?: unknown, params?: QueryParams): Promise<T> {
  const headers: Record<string, string> = {};
  let payload: BodyInit | undefined;
  if (body instanceof FormData) {
    payload = body;
  } else if (body != null) {
    headers['Content-Type'] = 'application/json';
    payload = JSON.stringify(body);
  }

  let res: Response;
  try {
    res = await fetchWithKey(apiUrl(path, params), {
      method,
      headers,
      body: payload,
      signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === 'TimeoutError') {
      throw new ApiError(0, null, `Nessuna risposta dal backend entro ${REQUEST_TIMEOUT_MS / 1000} s`);
    }
    throw new ApiError(0, null, 'Backend non raggiungibile');
  }

  if (!res.ok) throw await errorFromResponse(res);
  const text = await res.text();
  return (text ? JSON.parse(text) : undefined) as T;
}

export const http = {
  get: <T>(path: string, params?: QueryParams) => request<T>('GET', path, undefined, params),
  delete: <T = void>(path: string, params?: QueryParams) => request<T>('DELETE', path, undefined, params),
  post: <T = void>(path: string, body?: unknown, params?: QueryParams) => request<T>('POST', path, body, params),
  put: <T = void>(path: string, body?: unknown, params?: QueryParams) => request<T>('PUT', path, body, params),
  patch: <T = void>(path: string, body?: unknown, params?: QueryParams) => request<T>('PATCH', path, body, params),
};
