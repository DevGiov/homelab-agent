import { beforeEach, describe, expect, it, vi } from 'vitest';
import { jsonResponse, mockBackend } from '../test/backend';
import { fakeInstallation, INSTALLATION_KEY, loginRequired, PASSWORD } from '../test/installation';
import { getAccess } from './access';
import { login } from './auth';
import { ApiError, getApiKey, http, initApiConfig, openSocket, setApiKey } from './http';

beforeEach(() => localStorage.clear());

const threads = () => jsonResponse([]);
const keysSent = (requests: Array<{ path: string; headers: Headers }>) => requests.filter((r) => r.path === '/v1/threads').map((r) => r.headers.get('X-API-Key'));

describe('con il login', () => {
  it('nessuna X-API-Key, la chiave salvata si dimentica, e il cookie va con le richieste stesse-origine', async () => {
    setApiKey('salvata-prima');
    const { requests, fetchMock } = fakeInstallation({ 'GET /v1/threads': threads }, { signedIn: true });
    await initApiConfig();
    await http.get('/threads');
    expect(keysSent(requests)).toEqual([null]);
    expect(requests.every((r) => !r.headers.has('X-API-Key'))).toBe(true);
    expect(localStorage.getItem('main_agent_api_key')).toBeNull();
    expect(getApiKey()).toBe('');
    expect(fetchMock.mock.calls.find(([url]) => url === '/v1/threads')![1]!.credentials).toBe('same-origin');
    expect(getAccess().locked).toBe(false);
  });

  it('login_required porta alla pagina di login, senza ripetere la richiesta', async () => {
    const { requests } = fakeInstallation({ 'GET /v1/threads': threads });
    await initApiConfig();
    await expect(http.get('/threads')).rejects.toMatchObject({ status: 401 });
    expect(getAccess()).toMatchObject({ locked: true, covering: false });
    expect(keysSent(requests)).toEqual([null]);
    expect(requests.filter((r) => r.path === '/config.json')).toHaveLength(1);
  });

  it('una password sbagliata non è una sessione finita: un tentativo solo, niente rilettura, la pagina resta', async () => {
    const { requests, sent } = fakeInstallation({}, { signedIn: true });
    await initApiConfig();
    await expect(login('anna', 'sbagliata-di-sicuro')).rejects.toMatchObject({ status: 401 });
    expect(sent('POST', '/v1/auth/login')).toHaveLength(1);
    expect(requests.filter((r) => r.path === '/config.json')).toHaveLength(1);
    expect(getAccess().locked).toBe(false);
  });

  it('anche senza login, una password sbagliata non fa rileggere né ripetere', async () => {
    // Il cambio password di una scheda con la chiave in mano: la risposta è della password, non della chiave
    const { requests } = mockBackend({
      'GET /config.json': () => jsonResponse({ apiKey: INSTALLATION_KEY }),
      'POST /v1/auth/password': () => jsonResponse({ detail: { code: 'wrong_credentials', message: 'no' } }, 401),
    });
    await initApiConfig();
    await expect(http.post('/auth/password', {})).rejects.toMatchObject({ status: 401 });
    expect(requests.filter((r) => r.path === '/v1/auth/password')).toHaveLength(1);
    expect(requests.filter((r) => r.path === '/config.json')).toHaveLength(1);
  });

  it('un rifiuto in ritardo, partito prima di entrare, si ripete invece di richiudere la porta', async () => {
    let answer!: (res: Response) => void;
    let calls = 0;
    mockBackend({
      'GET /config.json': () => jsonResponse({ login: true }),
      'GET /v1/threads': () => (++calls === 1 ? new Promise<Response>((resolve) => (answer = resolve)) : jsonResponse(['dopo'])),
      'POST /v1/auth/login': () => jsonResponse({ user: { id: 'u1', name: 'anna' } }),
    });
    await initApiConfig();
    const slow = http.get('/threads');
    await new Promise((resolve) => setTimeout(resolve));
    await login('anna', PASSWORD);
    answer(loginRequired());
    await expect(slow).resolves.toEqual(['dopo']);
    expect(getAccess().locked).toBe(false);
  });

  it('il WebSocket della chiamata manda una chiave vuota, senza rileggere la configurazione', async () => {
    setApiKey('vecchia');
    const { requests } = fakeInstallation({}, { signedIn: true });
    await initApiConfig();
    vi.stubGlobal('WebSocket', class {});
    expect((await openSocket('/voice/call')).apiKey).toBe('');
    expect(requests.filter((r) => r.path === '/config.json')).toHaveLength(1);
  });

  it('il 429 porta con sé i secondi di Retry-After', async () => {
    mockBackend({
      'GET /v1/health': () =>
        new Response(JSON.stringify({ detail: { code: 'busy', message: 'Troppi accessi insieme.' } }), { status: 429, headers: { 'Retry-After': '7' } }),
    });
    const err = await http.get('/health').catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect((err as ApiError).retryAfter).toBe(7);
  });
});

describe('la scheda aperta quando nasce il primo utente', () => {
  it('la sua chiave non vale più: si dimentica e compare il login sopra l\'app in uso', async () => {
    const { requests, state } = fakeInstallation({ 'GET /v1/threads': threads }, { user: false });
    await initApiConfig();
    await http.get('/threads');
    setApiKey(INSTALLATION_KEY);
    state.user = true;
    await expect(http.get('/threads')).rejects.toMatchObject({ status: 401 });
    expect(getAccess()).toMatchObject({ login: true, locked: true, covering: true });
    // Con la chiave, poi una volta senza (il cookie poteva esserci)
    expect(keysSent(requests)).toEqual([INSTALLATION_KEY, INSTALLATION_KEY, null]);
    expect(localStorage.getItem('main_agent_api_key')).toBeNull();
  });

  it('se questo browser ha già il cookie (utente creato in un\'altra scheda) continua senza login', async () => {
    const { state } = fakeInstallation({ 'GET /v1/threads': threads }, { user: false });
    await initApiConfig();
    state.user = true;
    state.signedIn = true;
    await expect(http.get('/threads')).resolves.toEqual([]);
    expect(getAccess().locked).toBe(false);
  });

  it('anche da un 401 senza codice: si rilegge /config.json, che ora dice login', async () => {
    let config: object = { apiKey: 'vecchia' };
    const { requests } = mockBackend({ 'GET /config.json': () => jsonResponse(config) }, [
      [/^\/v1\//, (req) => (req.headers.has('X-API-Key') ? jsonResponse({ detail: 'no' }, 401) : jsonResponse(['col cookie']))],
    ]);
    await initApiConfig();
    config = { login: true };
    await expect(http.get('/threads')).resolves.toEqual(['col cookie']);
    expect(requests.filter((r) => r.path === '/config.json')).toHaveLength(2);
    expect(getAccess().login).toBe(true);
  });
});

describe('/config.json che non risponde', () => {
  it.each([
    ['rete caduta', () => Promise.reject(new TypeError('Failed to fetch'))],
    ['errore 500', () => new Response('errore', { status: 500 })],
    ['risposta che non è JSON (sviluppo)', () => new Response('<!doctype html>', { status: 200 })],
  ])('%s: nessuna pagina di login, e la chiave salvata resta', async (_label, config) => {
    setApiKey('salvata');
    mockBackend({ 'GET /config.json': config, 'GET /v1/threads': () => jsonResponse({ detail: 'no' }, 401) });
    await initApiConfig();
    await expect(http.get('/threads')).rejects.toMatchObject({ status: 401 });
    expect(getAccess()).toMatchObject({ login: false, locked: false });
    expect(localStorage.getItem('main_agent_api_key')).toBe('salvata');
  });
});
