import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { jsonResponse, mockBackend } from '../test/backend';
import { ApiError, apiUrl, formatDetail, getApiKey, http, initApiConfig, setApiKey } from './http';

beforeEach(() => localStorage.clear());
afterEach(() => vi.useRealTimers());

describe('apiUrl', () => {
  it('omette i parametri null e undefined', () => {
    expect(apiUrl('/automations/runs', { automation_id: undefined, status: null, limit: 50, favorite: false })).toBe(
      '/v1/automations/runs?limit=50&favorite=false'
    );
  });

  it('non aggiunge "?" senza parametri', () => {
    expect(apiUrl('/threads')).toBe('/v1/threads');
  });
});

describe('API key', () => {
  it('usa la chiave di /config.json se in localStorage non ce n\'è una', async () => {
    mockBackend({ 'GET /config.json': () => jsonResponse({ apiKey: 'dal-config' }) });
    await initApiConfig();
    expect(getApiKey()).toBe('dal-config');
    setApiKey('  dall-utente  ');
    expect(getApiKey()).toBe('dall-utente');
  });

  it('invia X-API-Key a ogni richiesta', async () => {
    setApiKey('segreta');
    const { requests } = mockBackend({ 'GET /v1/health': () => jsonResponse({ status: 'ok' }) });
    await http.get('/health');
    expect(requests[0].headers.get('X-API-Key')).toBe('segreta');
  });
});

describe('config.json non blocca il resto', () => {
  it('initApiConfig non lancia e, con /config.json appeso, scade dopo 3 s: le chiamate API aspettano fin lì, non oltre', async () => {
    vi.useFakeTimers();
    const hangs = (_: unknown, init?: RequestInit) =>
      new Promise<Response>((_resolve, reject) => init?.signal?.addEventListener('abort', () => reject(new DOMException('', 'AbortError'))));
    const { requests } = mockBackend({ 'GET /config.json': hangs as never, 'GET /v1/health': () => jsonResponse({ status: 'ok' }) });

    const config = initApiConfig();
    const call = http.get('/health');
    await vi.advanceTimersByTimeAsync(2900);
    expect(requests.filter((r) => r.path === '/v1/health')).toHaveLength(0);
    await vi.advanceTimersByTimeAsync(200);
    await config;
    await expect(call).resolves.toEqual({ status: 'ok' });
    expect(requests.filter((r) => r.path === '/v1/health')).toHaveLength(1);
  });
});

describe('la chiave arriva tardi o cambia', () => {
  const protectedBackend = (key: string, config: () => Response | Promise<Response>) =>
    mockBackend({ 'GET /config.json': config }, [
      [/^\/v1\//, (req) => (req.headers.get('X-API-Key') === key ? jsonResponse({ ok: req.body ?? true }) : jsonResponse({ detail: 'Chiave mancante' }, 401))],
    ]);

  it('la rete del telefono riprende dopo 3 s: le richieste partite senza chiave si ripetono con la chiave, e /config.json si rilegge una volta sola', async () => {
    vi.useFakeTimers();
    let online = false;
    const { requests } = mockBackend(
      {
        'GET /config.json': ((_: unknown, init?: RequestInit) =>
          online
            ? jsonResponse({ apiKey: 'tardiva' })
            : new Promise<Response>((_resolve, reject) => init?.signal?.addEventListener('abort', () => reject(new DOMException('', 'AbortError'))))) as never,
      },
      [[/^\/v1\//, (req) => (req.headers.get('X-API-Key') === 'tardiva' ? jsonResponse(req.path) : jsonResponse({ detail: 'no' }, 401))]],
    );
    void initApiConfig();
    const calls = Promise.all([http.get('/threads'), http.get('/voice'), http.post('/invoke', { task: 'ciao' })]);
    await vi.advanceTimersByTimeAsync(2900);
    online = true;
    await vi.advanceTimersByTimeAsync(200);
    await expect(calls).resolves.toEqual(['/v1/threads', '/v1/voice', '/v1/invoke']);
    expect(requests.filter((r) => r.path === '/config.json')).toHaveLength(2);
    expect(requests.filter((r) => r.path === '/v1/invoke').map((r) => r.body)).toEqual([{ task: 'ciao' }, { task: 'ciao' }]);
  });

  it('una chiave ruotata si rilegge senza ricaricare la pagina', async () => {
    let current = 'vecchia';
    mockBackend({ 'GET /config.json': () => jsonResponse({ apiKey: current }) }, [
      [/^\/v1\//, (req) => (req.headers.get('X-API-Key') === 'nuova' ? jsonResponse({ ok: true }) : jsonResponse({ detail: 'no' }, 401))],
    ]);
    await initApiConfig();
    current = 'nuova';
    await expect(http.get('/health')).resolves.toEqual({ ok: true });
  });

  it('una chiave sbagliata scritta dall\'utente resta un 401, senza ripetere la richiesta', async () => {
    setApiKey('sbagliata');
    const { requests } = protectedBackend('giusta', () => jsonResponse({ apiKey: 'giusta' }));
    await expect(http.get('/threads')).rejects.toMatchObject({ status: 401 });
    expect(requests.filter((r) => r.path === '/v1/threads')).toHaveLength(1);
  });

  it('anche gli stream e il WebSocket della chiamata usano la chiave riletta', async () => {
    let config = () => jsonResponse({ apiKey: '' });
    mockBackend({ 'GET /config.json': () => config() }, [
      [/^\/v1\//, (req) => (req.headers.get('X-API-Key') === 'riletta' ? jsonResponse({}) : jsonResponse({ detail: 'no' }, 401))],
    ]);
    vi.resetModules();
    const fresh = await import('./http');
    await fresh.initApiConfig();
    config = () => jsonResponse({ apiKey: 'riletta' });
    vi.stubGlobal('WebSocket', class {});
    expect((await fresh.openSocket('/voice/call')).apiKey).toBe('riletta');
    expect((await fresh.postStream('/voice/speak', {}, new AbortController().signal)).status).toBe(200);
  });
});

describe('http', () => {
  it('serializza il body JSON e restituisce i dati decodificati', async () => {
    const { requests } = mockBackend({ 'POST /v1/memory': (req) => jsonResponse({ id: 1, ...req.body }, 201) });
    const res = await http.post<{ id: number; content: string }>('/memory', { content: 'fatto' });
    expect(res).toEqual({ id: 1, content: 'fatto' });
    expect(requests[0].headers.get('Content-Type')).toBe('application/json');
  });

  it('lascia al browser il Content-Type dei FormData (boundary multipart)', async () => {
    const { requests } = mockBackend({ 'POST /v1/upload': () => jsonResponse({ ok: true }) });
    const form = new FormData();
    form.append('file', new Blob(['x']), 'x.png');
    await http.post('/upload', form);
    expect(requests[0].headers.has('Content-Type')).toBe(false);
    expect(requests[0].body).toBe(form);
  });

  it('non invia body per null (PATCH di toggle senza payload)', async () => {
    const fetchSpy = mockBackend({ 'PATCH /v1/automations/runs/r1/favorite': () => jsonResponse({}) }).fetchMock;
    await http.patch('/automations/runs/r1/favorite', null, { is_favorite: true });
    expect(fetchSpy.mock.calls[0][1]?.body).toBeUndefined();
    expect(String(fetchSpy.mock.calls[0][0])).toBe('/v1/automations/runs/r1/favorite?is_favorite=true');
  });

  it('restituisce undefined per una risposta vuota (204)', async () => {
    mockBackend({ 'DELETE /v1/permissions/3': () => new Response(null, { status: 204 }) });
    await expect(http.delete('/permissions/3')).resolves.toBeUndefined();
  });

  it('trasforma un 422 di Pydantic in ApiError con messaggio leggibile', async () => {
    mockBackend({
      'POST /v1/automations': () =>
        jsonResponse({ detail: [{ loc: ['body', 'workflow', 'steps'], msg: 'campo obbligatorio' }, { loc: ['body', 'name'], msg: 'troppo corto' }] }, 422),
    });
    const err = await http.post('/automations', {}).catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err.status).toBe(422);
    expect(err.message).toBe('workflow.steps: campo obbligatorio; name: troppo corto');
  });

  it('usa il detail stringa di FastAPI come messaggio', async () => {
    mockBackend({ 'GET /v1/threads/x': () => jsonResponse({ detail: 'Thread non trovato' }, 404) });
    await expect(http.get('/threads/x')).rejects.toMatchObject({ status: 404, message: 'Thread non trovato' });
  });

  it('spiega il 413 di nginx e ignora la sua pagina HTML', async () => {
    mockBackend({ 'POST /v1/upload': () => new Response('<html><body>413 Request Entity Too Large</body></html>', { status: 413 }) });
    await expect(http.post('/upload', {})).rejects.toThrow(/troppo grande.*413/);
  });

  it('usa un corpo testuale breve se non è JSON', async () => {
    mockBackend({ 'GET /v1/health': () => new Response('Bad Gateway', { status: 502 }) });
    await expect(http.get('/health')).rejects.toMatchObject({ status: 502, message: 'Bad Gateway' });
  });

  it('segnala il backend non raggiungibile come ApiError con status 0', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')));
    await expect(http.get('/health')).rejects.toMatchObject({ status: 0, message: 'Backend non raggiungibile' });
  });

  it('segnala il timeout con la durata', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new DOMException('timeout', 'TimeoutError')));
    await expect(http.get('/health')).rejects.toThrow('Nessuna risposta dal backend entro 120 s');
  });
});

describe('formatDetail', () => {
  it.each([
    ['stringa', '  errore  ', 'errore'],
    ['stringa vuota', '   ', null],
    ['oggetto con msg', { msg: 'm', error: 'e' }, 'm'],
    ['oggetto con error', { error: 'e' }, 'e'],
    ['oggetto senza campi noti', { code: 7 }, '{"code":7}'],
    ['lista vuota', [], null],
    ['assente', undefined, null],
  ])('%s', (_label, detail, expected) => {
    expect(formatDetail(detail)).toBe(expected);
  });
});
