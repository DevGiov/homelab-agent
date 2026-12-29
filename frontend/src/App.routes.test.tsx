import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { App } from './App';
import { jsonResponse, mockBackend, sseResponse, type RecordedRequest } from './test/backend';

// I componenti caricati a parte si importano qui: la loro prima trasformazione, lenta sotto carico, non conta nelle attese
import './components/automations/AutomationsView';
import './components/calendar/CalendarView';
import './components/memory/MemoryView';
import './components/metrics/MetricsView';
import './components/projects/ProjectsView';
import './components/tasks/TaskPage';

const THREADS = [
  { thread_id: 'thr-1', title: 'Volo Giappone 2027', last_message: 'Prenotato', checkpoint_count: 2 },
  { thread_id: 'thr-2', title: 'Backup del NAS', last_message: 'Fatto', checkpoint_count: 1 },
];

const EVENT = {
  id: 'evt-1',
  uid: 'evt-1@esempio.invalid',
  calendar_id: 'cal-1',
  summary: 'Cena di prova',
  dtstart: '2026-11-20T19:00:00Z',
  dtend: '2026-11-20T21:00:00Z',
  all_day: false,
  status: 'confirmed',
};

/**
 * Backend finto: elenco, dettaglio di ogni conversazione con un messaggio riconoscibile e una risposta con un link a un
 * evento, eliminazione, invio e un calendario con un evento.
 */
function setupBackend(threads = THREADS, projects: unknown[] = []) {
  return mockBackend(
    {
      'GET /v1/threads': () => jsonResponse(threads),
      'GET /v1/projects': () => jsonResponse({ available: true, reason: null, repo: null, projects }),
      'GET /v1/health': () => jsonResponse({ status: 'ok' }),
      'GET /v1/calendar/calendars': () =>
        jsonResponse([{ id: 'cal-1', name: 'Personale', color: '#3b82f6', source: 'local', is_visible: true, is_read_only: false }]),
      'GET /v1/calendar/events': () => jsonResponse([EVENT]),
      'POST /v1/invoke_stream': () =>
        sseResponse([
          { type: 'content', delta: 'Ciao' },
          { type: 'final', response: { mode: 'act', response: 'Ciao a te' } },
          '[DONE]',
        ]),
    },
    [
      [
        /^\/v1\/threads\/[^/]+$/,
        (req) => {
          if (req.method === 'DELETE') return jsonResponse({ status: 'ok' });
          const id = decodeURIComponent(req.path.split('/').pop()!);
          const thread = threads.find((t) => t.thread_id === id);
          // Come il backend: una conversazione sconosciuta ha uno storico vuoto, non un 404
          return jsonResponse({
            thread_id: id,
            title: thread?.title ?? null,
            messages: thread
              ? [
                  { id: `u-${id}`, sender: 'user', content: `Messaggio di ${id}`, timestamp: '10:00' },
                  { id: `a-${id}`, sender: 'assistant', content: `Ho segnato [la cena](#event-${EVENT.uid}).`, timestamp: '10:01' },
                ]
              : [],
          });
        },
      ],
    ],
  );
}

const historyLoads = (requests: RecordedRequest[], threadId: string) =>
  requests.filter((r) => r.method === 'GET' && r.path === `/v1/threads/${encodeURIComponent(threadId)}`).length;

const here = () => window.location.pathname + window.location.search;

/**
 * Voci aggiunte e sostituite da qui in poi. `history.length` non basta: una voce nuova toglie quelle "avanti" lasciate
 * dai test precedenti nella stessa cronologia di jsdom.
 */
const watchHistory = () => ({ push: vi.spyOn(window.history, 'pushState'), replace: vi.spyOn(window.history, 'replaceState') });

/** Indietro o avanti del browser: si aspetta il `popstate` che jsdom manda come il browser. */
const traverse = (delta: number) =>
  act(
    () =>
      new Promise<void>((resolve) => {
        window.addEventListener('popstate', () => resolve(), { once: true });
        window.history.go(delta);
      }),
  );

async function renderAt(url: string) {
  window.history.replaceState(null, '', url);
  const utils = render(<App />);
  await screen.findByRole('navigation', { name: 'Viste' });
  return utils;
}

const viewLink = (name: string) => within(screen.getByRole('navigation', { name: 'Viste' })).getByRole('link', { name });
const threadLink = (name: RegExp) =>
  within(screen.getByRole('list', { name: 'Conversazioni' })).getByRole('link', { name });

beforeEach(() => {
  // jsdom non implementa lo scorrimento della lista dei messaggi
  Element.prototype.scrollIntoView = vi.fn();
  vi.spyOn(console, 'warn').mockImplementation(() => {});
  try {
    localStorage.clear();
  } catch {
    // Senza storage valgono i default
  }
});
afterEach(() => {
  cleanup();
  window.history.replaceState(null, '', '/');
});

describe('App: una URL per ogni vista', () => {
  it('/memoria apre la memoria, segnata nella navigazione e nel titolo della scheda', async () => {
    setupBackend();
    await renderAt('/memoria');
    expect(await screen.findByRole('heading', { level: 2, name: 'Memoria' })).toBeTruthy();
    expect(viewLink('Memoria').getAttribute('aria-current')).toBe('page');
    expect(viewLink('Chat').hasAttribute('aria-current')).toBe(false);
    expect(document.title).toBe('Memoria · Assistente');
    // Niente chat né diagnostica fuori dalla chat
    expect(screen.queryByRole('textbox', { name: 'Messaggio' })).toBeNull();
  });

  it('/metriche e /calendario aprono le loro viste', async () => {
    setupBackend();
    await renderAt('/metriche');
    expect(await screen.findByRole('heading', { level: 2, name: 'Metriche' })).toBeTruthy();
    expect(document.title).toBe('Metriche · Assistente');
    cleanup();
    await renderAt('/calendario');
    expect(await screen.findByRole('heading', { level: 2, name: 'Calendario' }, { timeout: 5000 })).toBeTruthy();
    expect(document.title).toBe('Calendario · Assistente');
  });

  it('un percorso sconosciuto torna a / sostituendo la voce', async () => {
    setupBackend();
    window.history.replaceState(null, '', '/non-esiste/davvero?x=1');
    const history = watchHistory();
    await renderAt('/non-esiste/davvero?x=1');
    await waitFor(() => expect(here()).toBe('/'));
    expect(history.push).not.toHaveBeenCalled();
    expect(screen.getByRole('textbox', { name: 'Messaggio' })).toBeTruthy();
    expect(document.title).toBe('Nuova conversazione · Assistente');
  });

  it('scegliere una vista aggiunge una voce; indietro torna alla vista di prima', async () => {
    setupBackend();
    await renderAt('/automazioni');
    const history = watchHistory();
    fireEvent.click(viewLink('Metriche'));
    expect(here()).toBe('/metriche');
    expect(history.push).toHaveBeenCalledTimes(1);
    expect(history.replace).not.toHaveBeenCalled();
    expect(await screen.findByRole('heading', { level: 2, name: 'Metriche' })).toBeTruthy();

    await traverse(-1);
    expect(here()).toBe('/automazioni');
    expect(viewLink('Automazioni').getAttribute('aria-current')).toBe('page');
    expect(document.title).toBe('Automazioni · Assistente');
  });
});

describe('App: la pagina di un task', () => {
  it('/attivita/<id> apre la pagina del task, con il titolo della scheda e il link alla conversazione', async () => {
    setupBackend();
    const fetchBase = (globalThis.fetch as unknown as (...a: unknown[]) => Promise<Response>).bind(globalThis);
    vi.stubGlobal('fetch', (input: RequestInfo | URL, init?: RequestInit) => {
      const path = new URL(String(input), 'http://localhost').pathname;
      if (path === '/v1/tasks/tsk_x') {
        return Promise.resolve(
          jsonResponse({ task_id: 'tsk_x', thread_id: 'thr-1', request: 'Riordina le note', mode: 'act', status: 'completed', created_at: '2026-12-14T10:00:00Z', steps_done: 0, events: [] }),
        );
      }
      return fetchBase(input, init);
    });
    await renderAt('/attivita/tsk_x');
    expect(await screen.findByRole('heading', { level: 2, name: 'Attività' })).toBeTruthy();
    expect(await screen.findByText('Riordina le note')).toBeTruthy();
    expect(document.title).toBe('Attività · Assistente');
    expect(screen.getByRole('link', { name: /Torna alla conversazione/ }).getAttribute('href')).toBe('/c/thr-1');
    // Fuori dalla chat: niente compositore né diagnostica, e l'URL resta quella del task
    expect(screen.queryByRole('textbox', { name: 'Messaggio' })).toBeNull();
    expect(here()).toBe('/attivita/tsk_x');
    vi.unstubAllGlobals();
  });
});

describe('App: i progetti', () => {
  const SUMMARY = {
    slug: 'casa',
    title: 'Casa nuova',
    phase: 'plan',
    thread_id: null,
    items: { planned: 0, running: 0, done: 0, failed: 0, canceled: 0, skipped: 0 },
    code_repo: null,
    code_branch: null,
    created_at: '2026-11-30T10:00:00Z',
    updated_at: '2026-12-01T09:30:00Z',
    tasks: { total: 0, active: 0 },
  };

  it('/progetti apre l\'elenco, segnato nella navigazione e nel titolo della scheda', async () => {
    const { fetchMock } = setupBackend();
    const base = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation(async (input, init) =>
      new URL(String(input), 'http://localhost').pathname === '/v1/projects'
        ? jsonResponse({ available: true, reason: null, projects: [SUMMARY] })
        : base(input, init),
    );
    await renderAt('/progetti');
    expect(await screen.findByRole('heading', { level: 2, name: 'Progetti' })).toBeTruthy();
    expect(viewLink('Progetti').getAttribute('aria-current')).toBe('page');
    expect(viewLink('Progetti').getAttribute('href')).toBe('/progetti');
    expect(document.title).toBe('Progetti · Assistente');
    expect(await screen.findByRole('link', { name: 'Casa nuova' })).toBeTruthy();
  });

  it('aprire un progetto dall\'elenco aggiunge /progetti/<slug>; indietro torna all\'elenco', async () => {
    const { fetchMock } = setupBackend();
    const base = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation(async (input, init) => {
      const path = new URL(String(input), 'http://localhost').pathname;
      if (path === '/v1/projects') return jsonResponse({ available: true, reason: null, projects: [SUMMARY] });
      if (path === '/v1/projects/casa') return jsonResponse({ ...SUMMARY, tasks: [], items: [], files: [], files_error: null, events: [] });
      if (path.startsWith('/v1/executors')) return jsonResponse({ ready: false, clis: [], limits: {}, runner: { reachable: false, error: null }, repos: [] });
      return base(input, init);
    });
    await renderAt('/progetti');
    fireEvent.click(await screen.findByRole('link', { name: 'Casa nuova' }));
    expect(here()).toBe('/progetti/casa');
    expect(await screen.findByRole('heading', { level: 3, name: 'Casa nuova' })).toBeTruthy();
    expect(viewLink('Progetti').getAttribute('aria-current')).toBe('page');
    await waitFor(() => expect(document.title).toBe('casa · Progetti · Assistente'));
    await traverse(-1);
    expect(here()).toBe('/progetti');
    expect(await screen.findByRole('link', { name: 'Casa nuova' })).toBeTruthy();
  });
});

describe('App: una URL per ogni conversazione', () => {
  it('/c/<id> carica quella conversazione una volta sola', async () => {
    const { requests } = setupBackend();
    await renderAt('/c/thr-1');
    expect(await screen.findByText('Messaggio di thr-1')).toBeTruthy();
    expect(threadLink(/^Volo Giappone 2027/).getAttribute('aria-current')).toBe('true');
    await waitFor(() => expect(document.title).toBe('Volo Giappone 2027 · Assistente'));
    expect(historyLoads(requests, 'thr-1')).toBe(1);
  });

  it('scegliere una conversazione aggiunge /c/<id> e la carica una volta sola', async () => {
    const { requests } = setupBackend();
    await renderAt('/');
    const history = watchHistory();
    fireEvent.click(threadLink(/^Backup del NAS/));
    expect(here()).toBe('/c/thr-2');
    expect(history.push).toHaveBeenCalledTimes(1);
    expect(history.replace).not.toHaveBeenCalled();
    expect(await screen.findByText('Messaggio di thr-2')).toBeTruthy();
    expect(historyLoads(requests, 'thr-2')).toBe(1);
    expect(document.title).toBe('Backup del NAS · Assistente');
  });

  it('indietro e avanti tra vista, conversazione e vista ritrovano posto e storico senza ricaricarlo', async () => {
    const { requests } = setupBackend();
    await renderAt('/memoria');
    fireEvent.click(threadLink(/^Volo Giappone 2027/));
    expect(await screen.findByText('Messaggio di thr-1')).toBeTruthy();
    fireEvent.click(viewLink('Metriche'));
    expect(await screen.findByRole('heading', { level: 2, name: 'Metriche' })).toBeTruthy();

    await traverse(-1);
    expect(here()).toBe('/c/thr-1');
    expect(screen.getByText('Messaggio di thr-1')).toBeTruthy();
    await traverse(-1);
    expect(here()).toBe('/memoria');
    expect(await screen.findByRole('heading', { level: 2, name: 'Memoria' })).toBeTruthy();
    await traverse(1);
    expect(here()).toBe('/c/thr-1');
    expect(screen.getByText('Messaggio di thr-1')).toBeTruthy();
    expect(historyLoads(requests, 'thr-1')).toBe(1);
  });

  it('dalle altre viste il link "Chat" riporta all’ultima conversazione', async () => {
    const { requests } = setupBackend();
    await renderAt('/c/thr-2');
    expect(await screen.findByText('Messaggio di thr-2')).toBeTruthy();
    fireEvent.click(viewLink('Memoria'));
    expect(viewLink('Chat').getAttribute('href')).toBe('/c/thr-2');
    fireEvent.click(viewLink('Chat'));
    expect(here()).toBe('/c/thr-2');
    expect(screen.getByText('Messaggio di thr-2')).toBeTruthy();
    expect(historyLoads(requests, 'thr-2')).toBe(1);
  });

  it('"Nuova conversazione" porta a / come voce nuova', async () => {
    setupBackend();
    await renderAt('/c/thr-1');
    expect(await screen.findByText('Messaggio di thr-1')).toBeTruthy();
    const history = watchHistory();
    fireEvent.click(screen.getByRole('button', { name: 'Nuova conversazione' }));
    expect(here()).toBe('/');
    expect(history.push).toHaveBeenCalledTimes(1);
    expect(screen.queryByText('Messaggio di thr-1')).toBeNull();
    expect(document.title).toBe('Nuova conversazione · Assistente');
  });

  it.each(['/new', '/clear'])('%s nel campo apre una conversazione nuova senza mandare né cancellare niente', async (command) => {
    const { requests } = setupBackend();
    await renderAt('/c/thr-1');
    await screen.findByText('Messaggio di thr-1');
    const box = screen.getByRole('textbox', { name: 'Messaggio' }) as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: command } });
    fireEvent.keyDown(box, { key: 'Enter' });
    await waitFor(() => expect(here()).toBe('/'));
    expect(screen.queryByText('Messaggio di thr-1')).toBeNull();
    expect(box.value).toBe('');
    expect(requests.filter((r) => r.method === 'POST' || r.method === 'DELETE')).toEqual([]);
  });

  it('al primo messaggio la conversazione nuova prende il suo id al posto di /', async () => {
    const { requests } = setupBackend();
    await renderAt('/');
    const history = watchHistory();
    const input = screen.getByRole('textbox', { name: 'Messaggio' });
    fireEvent.change(input, { target: { value: 'Prenota un volo di prova' } });
    fireEvent.keyDown(input, { key: 'Enter' });

    await waitFor(() => expect(here()).toMatch(/^\/c\/thread_\d+_[0-9a-f]+$/));
    expect(history.push).not.toHaveBeenCalled();
    expect(history.replace).toHaveBeenCalledTimes(1);
    const threadId = decodeURIComponent(here().slice(3));
    expect(await screen.findByText('Ciao a te')).toBeTruthy();
    // Lo storico della conversazione appena nata non si carica: i messaggi sono già quelli in streaming
    expect(historyLoads(requests, threadId)).toBe(0);
    expect(within(screen.getByRole('region', { name: 'Messaggi' })).getByText('Prenota un volo di prova')).toBeTruthy();
    // La conversazione nuova è già nell'elenco (col titolo provvisorio: l'inizio del primo messaggio), senza ricaricare la pagina
    const list = screen.getByRole('list', { name: 'Conversazioni' });
    expect(within(list).getByRole('link', { name: /Prenota un volo di prova/ }).getAttribute('href')).toBe(`/c/${threadId}`);
  });

  it('il titolo generato dal modello arriva nell\'intestazione dopo il final, e la conversazione è già nell\'elenco', async () => {
    mockBackend({
      'GET /v1/threads': () => jsonResponse(THREADS),
      'GET /v1/health': () => jsonResponse({ status: 'ok' }),
      'POST /v1/invoke_stream': () =>
        sseResponse([{ type: 'final', response: { mode: 'ask', response: 'Ciao a te', thread_title: 'Volo di prova' } }, '[DONE]']),
    }, [[/^\/v1\/threads\/[^/]+$/, () => jsonResponse({ thread_id: 'x', messages: [] })]]);
    await renderAt('/');
    const input = screen.getByRole('textbox', { name: 'Messaggio' });
    fireEvent.change(input, { target: { value: 'Prenota un volo di prova' } });
    fireEvent.keyDown(input, { key: 'Enter' });

    // Il titolo del `final` è nell'intestazione appena il turno finisce
    await waitFor(() => expect(screen.getByRole('heading', { level: 2, name: 'Volo di prova' })).toBeTruthy());
    // La conversazione è nell'elenco; il titolo generato lo porta la seconda lettura (useThreads.test)
    expect(threadLink(/Prenota un volo di prova/)).toBeTruthy();
  });

  it('una conversazione che non esiste torna a / senza lasciare la voce', async () => {
    const { requests } = setupBackend();
    window.history.replaceState(null, '', '/c/inesistente');
    const history = watchHistory();
    await renderAt('/c/inesistente');
    await waitFor(() => expect(here()).toBe('/'));
    expect(history.push).not.toHaveBeenCalled();
    expect(historyLoads(requests, 'inesistente')).toBeLessThanOrEqual(1);
    expect(screen.getByRole('textbox', { name: 'Messaggio' })).toBeTruthy();
    expect(document.title).toBe('Nuova conversazione · Assistente');
  });

  it('eliminando la conversazione aperta la URL torna a /', async () => {
    setupBackend();
    await renderAt('/c/thr-1');
    expect(await screen.findByText('Messaggio di thr-1')).toBeTruthy();
    const history = watchHistory();
    fireEvent.click(screen.getByRole('button', { name: 'Elimina la conversazione Volo Giappone 2027' }));
    await waitFor(() => expect(here()).toBe('/'));
    expect(history.push).not.toHaveBeenCalled();
    expect(history.replace).toHaveBeenCalledTimes(1);
    expect(screen.queryByText('Messaggio di thr-1')).toBeNull();
  });

  it('tornando indietro a una conversazione eliminata la URL torna a /', async () => {
    setupBackend();
    await renderAt('/c/thr-1');
    expect(await screen.findByText('Messaggio di thr-1')).toBeTruthy();
    fireEvent.click(threadLink(/^Backup del NAS/));
    expect(await screen.findByText('Messaggio di thr-2')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Elimina la conversazione Volo Giappone 2027' }));
    await waitFor(() => expect(screen.queryByRole('link', { name: /^Volo Giappone 2027/ })).toBeNull());

    await traverse(-1);
    await waitFor(() => expect(here()).toBe('/'));
    expect(screen.queryByText('Messaggio di thr-1')).toBeNull();
  });

  it('eliminare tutto da un’altra vista non lascia una conversazione da riaprire', async () => {
    setupBackend();
    mockDeleteAll();
    await renderAt('/c/thr-1');
    expect(await screen.findByText('Messaggio di thr-1')).toBeTruthy();
    fireEvent.click(viewLink('Memoria'));
    fireEvent.click(screen.getByTitle('Elimina tutte le conversazioni'));
    fireEvent.click(screen.getByRole('button', { name: 'Elimina tutte' }));
    await waitFor(() => expect(viewLink('Chat').getAttribute('href')).toBe('/'));
    expect(here()).toBe('/memoria');
  });
});

describe('App: il calendario con un evento nella URL', () => {
  const dialog = () => screen.findByRole('dialog', { name: 'Modifica Evento' }, { timeout: 5000 });

  it('/calendario?evento=<uid> apre l’evento; chiuso, la URL torna a /calendario senza voci nuove', async () => {
    setupBackend();
    await renderAt(`/calendario?evento=${encodeURIComponent(EVENT.uid)}`);
    const modal = await dialog();
    expect(await within(modal).findByDisplayValue('Cena di prova')).toBeTruthy();
    expect(here()).toBe('/calendario?evento=evt-1%40esempio.invalid');
    expect(viewLink('Calendario').getAttribute('aria-current')).toBe('page');

    const history = watchHistory();
    fireEvent.click(within(modal).getByTitle('Chiudi'));
    await waitFor(() => expect(here()).toBe('/calendario'));
    expect(history.push).not.toHaveBeenCalled();
    expect(screen.queryByRole('dialog', { name: 'Modifica Evento' })).toBeNull();
  });

  it('un evento che non esiste lascia il calendario e corregge la URL', async () => {
    setupBackend();
    window.history.replaceState(null, '', '/calendario?evento=fantasma');
    const history = watchHistory();
    await renderAt('/calendario?evento=fantasma');
    await waitFor(() => expect(here()).toBe('/calendario'), { timeout: 5000 });
    expect(history.push).not.toHaveBeenCalled();
    expect(screen.queryByRole('dialog', { name: 'Modifica Evento' })).toBeNull();
  });

  it('dal link nella risposta al calendario con l’evento, e indietro alla conversazione', async () => {
    setupBackend();
    await renderAt('/c/thr-1');
    const link = await screen.findByRole('link', { name: 'la cena' });
    expect(link.getAttribute('href')).toBe('/calendario?evento=evt-1%40esempio.invalid');
    const history = watchHistory();
    fireEvent.click(link);
    expect(history.push).toHaveBeenCalledTimes(1);
    expect(await dialog()).toBeTruthy();
    expect(here()).toBe('/calendario?evento=evt-1%40esempio.invalid');

    await traverse(-1);
    expect(here()).toBe('/c/thr-1');
    expect(await screen.findByText('Messaggio di thr-1')).toBeTruthy();
    expect(screen.queryByRole('dialog', { name: 'Modifica Evento' })).toBeNull();
  });
});

/** DELETE /v1/threads sopra il backend corrente (mockBackend risponde 404 alle rotte senza handler). */
function mockDeleteAll() {
  const inner = globalThis.fetch;
  vi.stubGlobal('fetch', (input: RequestInfo | URL, init?: RequestInit) =>
    init?.method === 'DELETE' && new URL(String(input), 'http://localhost').pathname === '/v1/threads'
      ? Promise.resolve(jsonResponse({ status: 'ok' }))
      : inner(input, init),
  );
}

/** matchMedia finto a una larghezza fissa. */
function stubViewport(width: number) {
  vi.stubGlobal('matchMedia', (query: string) => ({
    matches: width >= Number(/min-width: (\d+)px/.exec(query)?.[1] ?? 0),
    addEventListener: () => {},
    removeEventListener: () => {},
  }));
}

describe('App: cassetti e cronologia su schermi piccoli', () => {
  it('indietro va al posto di prima e chiude il cassetto, senza voci per il cassetto', async () => {
    stubViewport(390);
    setupBackend();
    const { container } = await renderAt('/');
    const sidebar = container.querySelector('aside[aria-label="Barra laterale"]')!.parentElement!;
    const history = watchHistory();

    fireEvent.click(screen.getByTitle('Apri barra laterale conversazioni'));
    expect(sidebar.hasAttribute('inert')).toBe(false);
    // Aprire il cassetto non aggiunge voci: indietro non serve a chiuderlo
    expect(history.push).not.toHaveBeenCalled();
    fireEvent.click(threadLink(/^Volo Giappone 2027/));
    expect(sidebar.hasAttribute('inert')).toBe(true);
    expect(await screen.findByText('Messaggio di thr-1')).toBeTruthy();

    fireEvent.click(screen.getByTitle('Apri barra laterale conversazioni'));
    expect(sidebar.hasAttribute('inert')).toBe(false);
    await traverse(-1);
    expect(here()).toBe('/');
    expect(sidebar.hasAttribute('inert')).toBe(true);
  });
});

describe('App: la conversazione di un progetto', () => {
  const PROJECT = { slug: 'casa', title: 'Casa nuova', phase: 'running', thread_id: 'thr-2', code_repo: null, code_branch: null, tasks: { total: 0, active: 0 } };

  it('mostra "Progetto: <titolo>" con il link alla pagina del progetto solo nella sua conversazione', async () => {
    setupBackend(THREADS, [PROJECT]);
    await renderAt('/c/thr-2');
    const link = await screen.findByRole('link', { name: 'Progetto: Casa nuova' });
    expect(link.getAttribute('href')).toBe('/progetti/casa');
    cleanup();
    await renderAt('/c/thr-1');
    await screen.findByRole('textbox', { name: 'Messaggio' });
    expect(screen.queryByRole('link', { name: /^Progetto:/ })).toBeNull();
  });
});
