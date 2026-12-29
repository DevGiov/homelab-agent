// Isolata, Pulita e incognito attraverso l'app intera: ciò che la pagina mostra è ciò che parte davvero
// (docs/memory/CHAT_MODES_DESIGN.md). Il backend finto salva le modalità solo con un invio che lo raggiunge, e di una
// conversazione che non ha risponde «tutto spento», come quello vero.
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { App } from './App';
import { jsonResponse, mockBackend, openSseResponse, sseResponse, type RecordedRequest } from './test/backend';

const speaker = { play: vi.fn(), hold: vi.fn(), resume: vi.fn(), clear: vi.fn(), close: vi.fn() };
const microphone = { setMuted: vi.fn(), stop: vi.fn() };
vi.mock('./utils/callAudio', () => ({
  openMicrophone: () => Promise.resolve(microphone),
  CallSpeaker: function CallSpeaker() {
    return speaker;
  },
}));

class FakeSocket {
  static all: FakeSocket[] = [];
  static OPEN = 1;
  readyState = 1;
  binaryType = '';
  sent: unknown[] = [];
  onmessage: ((e: { data: unknown }) => void) | null = null;
  onclose: (() => void) | null = null;
  constructor() {
    FakeSocket.all.push(this);
  }
  addEventListener(_type: string, listener: () => void) {
    queueMicrotask(listener);
  }
  send(data: unknown) {
    this.sent.push(typeof data === 'string' ? JSON.parse(data) : data);
  }
  close() {
    this.readyState = 3;
  }
}

const LOST = 'L\'agente non ricorda più i messaggi qui sopra: la chat in incognito è scaduta o il servizio è ripartito.';

type Send = (body: any, init?: RequestInit) => Response | Promise<Response>;
interface Modes {
  isolated: boolean;
  clean: boolean;
}

/** Il backend, con ciò che il test può cambiare in corsa. */
function setup(options: { modes?: Record<string, Partial<Modes>>; history?: Record<string, object[]>; voice?: boolean } = {}) {
  const server = {
    /** Le conversazioni che il backend ha, con le loro modalità. */
    saved: new Map<string, Modes>(
      Object.entries({ 'thr-1': {}, 'thr-2': {}, ...options.modes }).map(([id, m]) => [id, { isolated: false, clean: false, ...m }]),
    ),
    history: { ...options.history } as Record<string, object[]>,
    listFails: false,
    detailsFail: false,
    /** Il livello salvato di una conversazione, quando il test lo cambia da un'altra scheda. */
    levels: {} as Record<string, string>,
    /** I messaggi ancora in coda sul backend. */
    queued: [] as { queue_id: string }[],
    /** Un turno in corso sul backend: cosa risponde la riconnessione al suo stream. */
    running: null as null | (() => Response),
    modesFail: false,
    patchFails: false,
    send: null as Send | null,
  };
  const deliver = (body: any) => {
    if (body.incognito) return;
    const now = server.saved.get(body.thread_id) ?? { isolated: false, clean: false };
    server.saved.set(body.thread_id, { isolated: body.isolated ?? now.isolated, clean: body.clean ?? now.clean });
  };
  const ok: Send = (body) => {
    deliver(body);
    return sseResponse([{ type: 'final', response: { mode: 'chat', response: 'Risposta' } }, '[DONE]']);
  };
  const idOf = (path: string) => decodeURIComponent(path.split('/')[3]);
  const backend = mockBackend(
    {
      'GET /v1/threads': () =>
        server.listFails
          ? jsonResponse({ detail: 'giù' }, 503)
          : jsonResponse([
              { thread_id: 'thr-1', title: 'Prima salvata', last_message: 'x', checkpoint_count: 1 },
              { thread_id: 'thr-2', title: 'Seconda salvata', last_message: 'x', checkpoint_count: 1 },
            ]),
      'GET /v1/health': () => jsonResponse({ status: 'ok' }),
      'GET /v1/voice': () => jsonResponse({ listen: Boolean(options.voice), speak: Boolean(options.voice), max_seconds: 60 }),
      'GET /v1/tasks': () => jsonResponse([]),
      'GET /v1/executors': () =>
        jsonResponse({
          ready: true,
          clis: [{ id: 'claude', name: 'Claude Code', enabled: true, available: true, running: 0, today: 0 }],
          limits: {},
          runner: { reachable: true, error: null },
        }),
      'GET /v1/executors/repos': () => jsonResponse({ repos: [{ path: 'demo/repo', branch: 'main', kind: 'own' }] }),
      'POST /v1/tasks/external': () => jsonResponse({ task_id: 'n', thread_id: 'thr-9', request: 'x', status: 'submitted' }, 201),
      'POST /v1/invoke_stream': (req, init) => (server.send ?? ok)(req.body, init),
      'POST /v1/chat/stop': () => jsonResponse({ stopped: true }),
    },
    [
      [/^\/v1\/incognito\/[^/]+$/, () => new Response(null, { status: 204 })],
      [
        /^\/v1\/threads\/[^/]+\/modes$/,
        (req) => {
          const id = idOf(req.path);
          const found = server.saved.get(id);
          if (req.method === 'PATCH') {
            if (server.patchFails) return jsonResponse({ detail: 'disco pieno' }, 500);
            if (!found) return jsonResponse({ detail: { code: 'no_conversation' } }, 404);
            const next = { isolated: req.body.isolated ?? found.isolated, clean: req.body.clean ?? found.clean };
            server.saved.set(id, next);
            return jsonResponse({ ...next, remembered: 0, forgotten: 0 });
          }
          if (server.modesFail) return jsonResponse({ detail: 'giù' }, 503);
          return jsonResponse({ ...(found ?? { isolated: false, clean: false }), remembered: 0 });
        },
      ],
      [
        /^\/v1\/threads\/[^/]+\/sensitivity$/,
        (req) => {
          server.levels[idOf(req.path)] = req.body.level;
          return jsonResponse({ thread_id: idOf(req.path), sensitivity_level: req.body.level, previous: 'public' });
        },
      ],
      [/^\/v1\/threads\/[^/]+\/stream$/, () => server.running!()],
      [/^\/v1\/threads\/[^/]+\/queue\/[^/]+$/, () => jsonResponse({})],
      [
        /^\/v1\/threads\/[^/]+$/,
        async (req) => {
          // Come su una rete vera: tra una risposta e la successiva la pagina fa in tempo a ridisegnarsi
          await new Promise((r) => setTimeout(r, 5));
          return server.detailsFail
            ? jsonResponse({ detail: 'giù' }, 503)
            : jsonResponse({
                messages: server.history[idOf(req.path)] ?? [],
                is_active: server.running !== null,
                queued: server.queued,
                sensitivity_level: server.levels[idOf(req.path)],
              });
        },
      ],
    ],
  );
  return { ...backend, server, ok, deliver };
}

const HISTORY = [
  { id: 'u1', sender: 'user', content: 'domanda salvata', timestamp: '10:00' },
  { id: 'a1', sender: 'assistant', content: 'risposta salvata', timestamp: '10:00' },
];

const openOptions = () => {
  if (!screen.queryByRole('dialog', { name: "Opzioni dell'invio" })) fireEvent.click(screen.getByRole('button', { name: 'Opzioni' }));
};
const toggle = (name: 'Isolata' | 'Pulita' | 'Incognito') => {
  openOptions();
  return screen.getByRole('checkbox', { name: new RegExp(`^${name}`) }) as HTMLInputElement;
};
const chooseLevel = (name: 'Interni' | 'Privati') => {
  openOptions();
  fireEvent.click(screen.getByRole('button', { name }));
};
const box = () => screen.getByRole('textbox', { name: 'Messaggio' }) as HTMLTextAreaElement;
const send = (text: string) => {
  fireEvent.change(box(), { target: { value: text } });
  fireEvent.keyDown(box(), { key: 'Enter' });
};
const banner = () => screen.queryByTestId('memory-banner')?.textContent ?? null;
const sent = (requests: RecordedRequest[]) => requests.filter((r) => r.path === '/v1/invoke_stream').map((r) => r.body);
const threadList = () => within(screen.getByRole('list', { name: 'Conversazioni' }));
const openThread = (name: RegExp) => fireEvent.click(threadList().getByRole('link', { name }));
const views = () => within(screen.getByRole('navigation', { name: 'Viste' }));
const leaveAndReturn = () => {
  fireEvent.click(views().getByRole('link', { name: 'Metriche' }));
  fireEvent.click(views().getByRole('link', { name: 'Chat' }));
};
const settle = () => act(() => new Promise<void>((r) => setTimeout(r, 30)));
const openedId = () => window.location.pathname.slice('/c/'.length);
/** Il turno è finito: il campo non dice più che il messaggio andrebbe in coda. */
const idle = () => waitFor(() => expect(box().placeholder).toBe('Scrivi un messaggio...'));

async function renderApp() {
  render(<App />);
  await screen.findByRole('link', { name: /^Prima salvata/ });
}

/** Manda un messaggio e aspetta che sia arrivato al backend e che il turno sia finito. */
async function turn(requests: RecordedRequest[], text: string) {
  const before = sent(requests).length;
  send(text);
  await waitFor(() => expect(sent(requests)).toHaveLength(before + 1));
  await idle();
  await settle();
}

const regenerate = () => fireEvent.click(screen.getAllByRole('button', { name: /^Rigenera/ }).at(-1)!);
const editLastPrompt = (text: string) => {
  fireEvent.click(screen.getAllByTitle('Modifica prompt').at(-1)!);
  fireEvent.change(screen.getByRole('textbox', { name: 'Prompt' }), { target: { value: text } });
  // Il primo «Invia» è quello dell'editor, sopra il campo del messaggio
  fireEvent.click(screen.getAllByRole('button', { name: 'Invia' })[0]);
};

beforeEach(() => {
  Element.prototype.scrollIntoView = vi.fn();
  vi.spyOn(console, 'warn').mockImplementation(() => {});
  vi.spyOn(console, 'error').mockImplementation(() => {});
  localStorage.clear();
  window.history.replaceState(null, '', '/');
  FakeSocket.all = [];
  vi.stubGlobal('WebSocket', FakeSocket);
  vi.stubGlobal('MediaRecorder', class {});
  // Un oggetto piano: i getter di jsdom (`userAgent`) rifiutano un prototipo ereditato
  vi.stubGlobal('navigator', { userAgent: 'jsdom', mediaDevices: { getUserMedia: vi.fn() } });
});
afterEach(cleanup);

describe('Ogni invio porta le modalità che la pagina mostra', () => {
  it.each([false, true])('primo invio isolato e pulito fallito (GET /modes in errore: %s): il secondo resta così', async (modesFail) => {
    const { requests, server } = setup();
    server.modesFail = modesFail;
    server.send = () => jsonResponse({ detail: 'giù' }, 503);
    await renderApp();
    fireEvent.click(toggle('Isolata'));
    fireEvent.click(toggle('Pulita'));
    await turn(requests, 'segreto');
    expect(banner()).toContain('Isolata e pulita');
    server.send = null;
    await turn(requests, 'segreto');
    expect(sent(requests)[1]).toMatchObject({ thread_id: openedId(), isolated: true, clean: true });
    expect(banner()).toContain('Isolata e pulita');
  });

  it('anche in una conversazione salvata, a ogni messaggio', async () => {
    const { requests } = setup({ modes: { 'thr-1': { isolated: true, clean: true } } });
    await renderApp();
    openThread(/^Prima salvata/);
    await waitFor(() => expect(toggle('Isolata').checked).toBe(true));
    await turn(requests, 'uno');
    expect(sent(requests)[0]).toMatchObject({ thread_id: 'thr-1', isolated: true, clean: true });
  });

  it('dopo un ricaricamento della pagina a metà di una conversazione', async () => {
    window.history.replaceState(null, '', '/c/thr-1');
    const { requests } = setup({ modes: { 'thr-1': { isolated: true } }, history: { 'thr-1': HISTORY } });
    await renderApp();
    await waitFor(() => expect(banner()).toContain('Isolata'));
    await turn(requests, 'ancora');
    expect(sent(requests)[0]).toMatchObject({ isolated: true });
    expect(sent(requests)[0]).not.toHaveProperty('clean');
  });

  it('anche quando va in coda dietro un turno', async () => {
    const { requests, server, deliver } = setup();
    let posts = 0;
    server.send = (body, init) => {
      if (++posts > 1) return sseResponse([{ type: 'queued', thread_id: body.thread_id, queue_id: 'q1', position: 1 }, '[DONE]']);
      deliver(body);
      return openSseResponse([{ type: 'mode', mode: 'chat' }], init?.signal);
    };
    await renderApp();
    fireEvent.click(toggle('Isolata'));
    send('prima');
    await waitFor(() => expect(sent(requests)).toHaveLength(1));
    send('in coda');
    await waitFor(() => expect(sent(requests)).toHaveLength(2));
    expect(sent(requests)[1]).toMatchObject({ input: 'in coda', isolated: true });
  });

  it('rigenerando e modificando', async () => {
    const { requests } = setup({ modes: { 'thr-1': { isolated: true, clean: true } }, history: { 'thr-1': HISTORY } });
    await renderApp();
    openThread(/^Prima salvata/);
    await waitFor(() => expect(banner()).toContain('Isolata e pulita'));
    await screen.findAllByRole('button', { name: /^Rigenera/ });
    regenerate();
    await waitFor(() => expect(sent(requests)).toHaveLength(1));
    expect(sent(requests)[0]).toMatchObject({ input: 'domanda salvata', isolated: true, clean: true });
    await idle();
    editLastPrompt('corretta');
    await waitFor(() => expect(sent(requests)).toHaveLength(2));
    expect(sent(requests)[1]).toMatchObject({ input: 'corretta', isolated: true, clean: true });
  });

  it('avviando un piano proposto: il pulsante non sa di modalità e livello, li mette la pagina', async () => {
    const { requests, server, ok, deliver } = setup();
    server.send = (body) => {
      deliver(body);
      return sseResponse([{ type: 'final', response: { mode: 'plan', response: 'Ecco il piano', plan_steps: ['controlla il disco'] } }, '[DONE]']);
    };
    await renderApp();
    fireEvent.click(toggle('Isolata'));
    chooseLevel('Privati');
    await turn(requests, 'fai un piano');
    server.send = ok;
    fireEvent.click(screen.getByRole('button', { name: /Avvia Esecuzione Piano/ }));
    await waitFor(() => expect(sent(requests)).toHaveLength(2));
    expect(sent(requests)[1]).toMatchObject({ force_mode: 'act', isolated: true, sensitivity: 'private' });
  });

  it('rigenerando un invio fallito: con le modalità e il livello scelti, che il backend non ha mai avuto', async () => {
    const { requests, server } = setup();
    server.send = () => jsonResponse({ detail: 'giù' }, 503);
    await renderApp();
    fireEvent.click(toggle('Isolata'));
    chooseLevel('Privati');
    await turn(requests, 'segreto');
    server.send = null;
    regenerate();
    await waitFor(() => expect(sent(requests)).toHaveLength(2));
    expect(sent(requests)[1]).toMatchObject({ input: 'segreto', isolated: true, sensitivity: 'private' });
  });
});

describe('La riga sopra la chat e le scelte non spariscono di nascosto', () => {
  it('un livello alzato da un\'altra scheda vale alla riapertura, e il messaggio dopo lo porta', async () => {
    const { requests, server } = setup({ history: { 'thr-1': HISTORY, 'thr-2': HISTORY } });
    await renderApp();
    openThread(/^Prima salvata/);
    await screen.findByText('domanda salvata');
    chooseLevel('Interni');
    await waitFor(() => expect(server.levels['thr-1']).toBe('internal'));
    openThread(/^Seconda salvata/);
    await settle();
    server.levels['thr-1'] = 'private';
    openThread(/^Prima salvata/);
    await waitFor(() => expect(screen.getByTestId('sensitivity-bar').textContent).toContain('Dati privati'));
    await turn(requests, 'ancora');
    expect(sent(requests)[0]).toMatchObject({ thread_id: 'thr-1', sensitivity: 'private' });
  });

  it('cambiando vista la bozza resta', async () => {
    const { requests } = setup();
    await renderApp();
    fireEvent.click(toggle('Isolata'));
    leaveAndReturn();
    await screen.findByRole('textbox', { name: 'Messaggio' });
    expect(banner()).toContain('Isolata');
    await turn(requests, 'uno');
    expect(sent(requests)[0]).toMatchObject({ isolated: true });
  });

  it('cambiando vista dopo un primo invio fallito la scelta resta', async () => {
    const { requests, server } = setup();
    server.send = () => jsonResponse({ detail: 'giù' }, 503);
    await renderApp();
    fireEvent.click(toggle('Pulita'));
    await turn(requests, 'uno');
    server.send = null;
    leaveAndReturn();
    await settle();
    expect(banner()).toContain('Pulita');
    await turn(requests, 'due');
    expect(sent(requests)[1]).toMatchObject({ clean: true });
  });

  it('dopo un primo invio fallito si possono ancora cambiare, anche se il backend non ha la conversazione', async () => {
    const { requests, server } = setup();
    server.send = () => jsonResponse({ detail: 'giù' }, 503);
    await renderApp();
    await turn(requests, 'uno');
    server.send = null;
    await waitFor(() => expect(toggle('Isolata').disabled).toBe(false));
    fireEvent.click(toggle('Isolata'));
    await settle();
    expect(screen.queryByText(/Modalità non salvata/)).toBeNull();
    expect(banner()).toContain('Isolata');
    await turn(requests, 'due');
    expect(sent(requests)[1]).toMatchObject({ isolated: true });
  });

  it('una lettura che dice spenta una modalità salvata lo dice, e la riga sparisce', async () => {
    const { requests, server } = setup();
    await renderApp();
    fireEvent.click(toggle('Isolata'));
    await turn(requests, 'uno');
    const id = openedId();
    // Un'altra scheda la spegne
    server.saved.set(id, { isolated: false, clean: false });
    openThread(/^Seconda salvata/);
    await settle();
    act(() => window.history.back());
    await screen.findByText(/non è più Isolata/);
    expect(banner()).toBeNull();
    await turn(requests, 'due');
    expect(sent(requests)[1]).not.toHaveProperty('isolated');
  });

  it('lo dice anche se la lettura dopo il primo invio era fallita', async () => {
    const { requests, server } = setup();
    server.modesFail = true;
    await renderApp();
    fireEvent.click(toggle('Isolata'));
    await turn(requests, 'uno');
    const id = openedId();
    server.saved.set(id, { isolated: false, clean: false });
    server.modesFail = false;
    openThread(/^Seconda salvata/);
    await settle();
    act(() => window.history.back());
    await screen.findByText(/non è più Isolata/);
    expect(banner()).toBeNull();
  });

  it('una modalità accesa altrove compare, con un avviso', async () => {
    const { server } = setup();
    await renderApp();
    openThread(/^Prima salvata/);
    await waitFor(() => expect(toggle('Isolata').disabled).toBe(false));
    server.saved.set('thr-1', { isolated: false, clean: true });
    openThread(/^Seconda salvata/);
    await settle();
    openThread(/^Prima salvata/);
    await screen.findByText(/ora questa chat è Pulita/);
    expect(banner()).toContain('Pulita');
  });
});

describe('La chiamata non parte senza le modalità mostrate', () => {
  const callButton = () => screen.queryByRole('button', { name: /^Chiama$/ });
  const startCall = async () => fireEvent.click(await screen.findByRole('button', { name: 'Chiama' }));

  it('non si offre finché il backend non ha le modalità scelte', async () => {
    const { requests, server } = setup({ voice: true });
    server.send = () => jsonResponse({ detail: 'giù' }, 503);
    await renderApp();
    await waitFor(() => expect(callButton()).toBeTruthy());
    fireEvent.click(toggle('Isolata'));
    await turn(requests, 'uno');
    expect(callButton()).toBeNull();
  });

  it('prima di partire le ripete al backend; se non ci riesce non parte e lo dice', async () => {
    const { requests, server } = setup({ voice: true, modes: { 'thr-1': { isolated: true } } });
    await renderApp();
    openThread(/^Prima salvata/);
    await waitFor(() => expect(banner()).toContain('Isolata'));
    server.patchFails = true;
    await startCall();
    await screen.findByText(/Chiamata non avviata/);
    expect(FakeSocket.all).toHaveLength(0);
    server.patchFails = false;
    // Un'altra scheda l'ha spenta nel frattempo: la pagina dice Isolata, quindi la chiamata parte isolata
    server.saved.set('thr-1', { isolated: false, clean: false });
    await startCall();
    await waitFor(() => expect(FakeSocket.all).toHaveLength(1));
    expect(server.saved.get('thr-1')).toMatchObject({ isolated: true });
    expect(requests.filter((r) => r.method === 'PATCH').at(-1)!.body).toEqual({ isolated: true });
  });

  it('la prima frase dà l\'id alla chat nuova, che tiene il livello scelto', async () => {
    setup({ voice: true });
    await renderApp();
    chooseLevel('Privati');
    await startCall();
    await screen.findByRole('group', { name: 'Chiamata in corso' });
    const socket = FakeSocket.all[0];
    await act(async () => {
      socket.onmessage!({ data: JSON.stringify({ type: 'heard', text: 'ciao' }) });
      socket.onmessage!({ data: JSON.stringify({ type: 'turn', thread_id: 'thr-9' }) });
    });
    await settle();
    expect(openedId()).toBe('thr-9');
    expect(screen.getByTestId('sensitivity-bar').textContent).toContain('Dati privati');
  });

  it('in chiamata su una chat nuova le modalità non si cambiano, né il livello', async () => {
    setup({ voice: true });
    await renderApp();
    await startCall();
    await screen.findByRole('group', { name: 'Chiamata in corso' });
    for (const name of ['Isolata', 'Pulita', 'Incognito'] as const) expect(toggle(name).disabled).toBe(true);
    chooseLevel('Privati');
    await screen.findByText('Il livello si cambia a chiamata finita.');
    expect(screen.queryByTestId('sensitivity-bar')).toBeNull();
  });
});

describe('Lavoro esterno', () => {
  const openPanel = async () => {
    fireEvent.click(screen.getByRole('button', { name: /^Attività/ }));
    return within(await screen.findByRole('dialog', { name: 'Attività' }));
  };
  const startJob = async (panel: ReturnType<typeof within>) => {
    fireEvent.click(await panel.findByRole('button', { name: 'Nuovo lavoro esterno' }));
    const form = within(screen.getByRole('form', { name: 'Nuovo lavoro esterno' }));
    await form.findByRole('option', { name: 'demo/repo' });
    fireEvent.change(form.getByLabelText('Repository', { selector: 'select' }), { target: { value: 'demo/repo' } });
    fireEvent.change(form.getByLabelText('Richiesta'), { target: { value: 'Aggiungi i test' } });
    fireEvent.click(form.getByRole('button', { name: /Avvia il lavoro/ }));
  };
  const jobs = (requests: RecordedRequest[]) => requests.filter((r) => r.path === '/v1/tasks/external').map((r) => r.body);

  it('in incognito non si offre, e dice perché', async () => {
    const { requests } = setup();
    await renderApp();
    fireEvent.click(toggle('Incognito'));
    let panel = await openPanel();
    await panel.findByText(/In incognito non si avviano lavori esterni/);
    await settle();
    expect(panel.queryByRole('button', { name: 'Nuovo lavoro esterno' })).toBeNull();
    fireEvent.click(panel.getByRole('button', { name: 'Chiudi' }));
    await turn(requests, 'riservato');
    panel = await openPanel();
    await panel.findByText(/In incognito non si avviano lavori esterni/);
    await settle();
    expect(panel.queryByRole('button', { name: 'Nuovo lavoro esterno' })).toBeNull();
  });

  it('da una chat nuova isolata e pulita parte isolato e pulito', async () => {
    const { requests } = setup();
    await renderApp();
    fireEvent.click(toggle('Isolata'));
    fireEvent.click(toggle('Pulita'));
    await startJob(await openPanel());
    await waitFor(() => expect(jobs(requests)).toHaveLength(1));
    expect(jobs(requests)[0]).toMatchObject({ thread_id: null, isolated: true, clean: true });
  });

  it('da una chat normale non manda le modalità', async () => {
    const { requests } = setup();
    await renderApp();
    await startJob(await openPanel());
    await waitFor(() => expect(jobs(requests)).toHaveLength(1));
    expect(jobs(requests)[0]).not.toHaveProperty('isolated');
    expect(jobs(requests)[0]).not.toHaveProperty('clean');
  });

  it('un rifiuto per l\'incognito mostra il suo messaggio', async () => {
    const { fetchMock } = setup();
    const normal = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation(async (input, init) =>
      String(input).endsWith('/tasks/external')
        ? jsonResponse({ detail: { code: 'incognito', message: 'In incognito non si salva nulla.' } }, 409)
        : normal(input, init),
    );
    await renderApp();
    await startJob(await openPanel());
    await screen.findByText('In incognito non si salva nulla.');
  });
});

describe('Incognito: ogni turno dice quanti messaggi vengono prima', () => {
  const keeps = (requests: RecordedRequest[]) => sent(requests).map((b) => b.incognito_keep);
  const lostAnswer = () =>
    sseResponse([{ type: 'final', response: { mode: 'chat', response: 'Risposta dopo', incognito_lost: true } }, '[DONE]']);

  it('anche un messaggio nuovo, senza contare ciò che non è arrivato né gli errori', async () => {
    const { requests, server } = setup();
    await renderApp();
    fireEvent.click(toggle('Incognito'));
    await turn(requests, 'uno');
    server.send = () => jsonResponse({ detail: 'rotto' }, 503);
    await turn(requests, 'fallisce');
    server.send = () => Promise.reject(new TypeError('rete caduta'));
    await turn(requests, 'non parte');
    await screen.findAllByText(/non si sa se il messaggio è arrivato/);
    server.send = () => sseResponse([{ type: 'error', error: 'il modello non risponde' }]);
    await turn(requests, 'arriva ma sbaglia');
    server.send = null;
    await turn(requests, 'ultimo');
    // uno e la risposta; poi solo la domanda arrivata, senza il suo errore
    expect(keeps(requests)).toEqual([0, 2, 2, 2, 3]);
  });

  it('in coda conta il turno in corso e i messaggi che partiranno prima', async () => {
    const { requests, server } = setup();
    let posts = 0;
    server.send = (body, init) =>
      ++posts > 1
        ? sseResponse([{ type: 'queued', thread_id: body.thread_id, queue_id: `q${posts}`, position: posts - 1 }, '[DONE]'])
        : openSseResponse([], init?.signal);
    await renderApp();
    fireEvent.click(toggle('Incognito'));
    send('prima');
    await waitFor(() => expect(sent(requests)).toHaveLength(1));
    send('seconda');
    await screen.findByText('seconda');
    send('terza');
    await waitFor(() => expect(sent(requests)).toHaveLength(3));
    expect(keeps(requests)).toEqual([0, 2, 4]);
  });

  it.each([
    ['nessuno tolto: l\'agente ha perso i messaggi', false, 1],
    ['quello prima tolto dalla coda: il conto era di troppo, non ha perso nulla', true, 0],
  ])('un messaggio in coda, %s', async (_name, removes, lines) => {
    const { requests, server } = setup();
    let posts = 0;
    let first!: ReturnType<typeof openSseResponse>;
    server.send = (body, init) =>
      ++posts > 1
        ? sseResponse([{ type: 'queued', thread_id: body.thread_id, queue_id: `q${posts}`, position: posts - 1 }, '[DONE]'])
        : (first = openSseResponse([], init?.signal));
    await renderApp();
    fireEvent.click(toggle('Incognito'));
    send('prima');
    await waitFor(() => expect(sent(requests)).toHaveLength(1));
    send('seconda');
    await screen.findByText('seconda');
    send('terza');
    await screen.findByText('terza');
    if (removes) {
      fireEvent.click(screen.getAllByRole('button', { name: 'Togli dalla coda' })[0]);
      await waitFor(() => expect(screen.queryByText('seconda')).toBeNull());
    }
    server.running = lostAnswer;
    await act(async () => {
      first.push([{ type: 'final', response: { mode: 'chat', response: 'Uno' }, queued_next: true }, '[DONE]']);
      first.end();
    });
    await screen.findByText('Risposta dopo');
    expect(screen.queryAllByText(LOST)).toHaveLength(lines);
  });

  it('dopo un turno finito in errore segue il messaggio in coda, senza dire che l\'agente ha perso qualcosa', async () => {
    const { requests, server } = setup();
    let posts = 0;
    let first!: ReturnType<typeof openSseResponse>;
    server.send = (body, init) =>
      ++posts > 1
        ? sseResponse([{ type: 'queued', thread_id: body.thread_id, queue_id: `q${posts}`, position: posts - 1 }, '[DONE]'])
        : (first = openSseResponse([], init?.signal));
    await renderApp();
    fireEvent.click(toggle('Incognito'));
    send('prima');
    await waitFor(() => expect(sent(requests)).toHaveLength(1));
    send('seconda');
    await screen.findByText('seconda');
    send('terza');
    await screen.findByText('terza');
    // Il backend li fa partire uno dopo l'altro: anche il secondo finisce in errore, il terzo risponde
    let follows = 0;
    server.queued = [{ queue_id: 'q3' }];
    server.running = () => {
      if (++follows > 1) return lostAnswer();
      server.queued = [];
      return sseResponse([{ type: 'error', error: 'rotto ancora' }]);
    };
    await act(async () => {
      first.push([{ type: 'error', error: 'rotto' }]);
    });
    await screen.findByText('Risposta dopo');
    expect(screen.getByText('Errore: rotto ancora')).toBeTruthy();
    expect(screen.queryByText(LOST)).toBeNull();
    server.running = null;
    server.send = null;
    await idle();
    await turn(requests, 'quarta');
    // le tre domande arrivate e l'unica risposta: gli errori non si contano
    expect(sent(requests).at(-1)!.incognito_keep).toBe(4);
  });

  it('se l\'agente non ricorda più lo dice prima della risposta, e da lì riconta', async () => {
    const { requests, server } = setup();
    await renderApp();
    fireEvent.click(toggle('Incognito'));
    await turn(requests, 'uno');
    server.send = lostAnswer;
    await turn(requests, 'due');
    const line = screen.getByText(LOST);
    const follows = (a: Node, b: Node) => Boolean(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);
    expect(follows(screen.getByText('due'), line)).toBe(true);
    expect(follows(line, screen.getByText('Risposta dopo'))).toBe(true);
    server.send = null;
    await turn(requests, 'tre');
    expect(keeps(requests)).toEqual([0, 2, 2]);
  });

  it('rigenerare la risposta che l\'ha detto tiene la riga e non riconta ciò che sta sopra', async () => {
    const { requests, server } = setup();
    await renderApp();
    fireEvent.click(toggle('Incognito'));
    await turn(requests, 'uno');
    server.send = lostAnswer;
    await turn(requests, 'due');
    server.send = null;
    regenerate();
    await waitFor(() => expect(sent(requests)).toHaveLength(3));
    await idle();
    expect(keeps(requests)[2]).toBe(0);
    expect(screen.getByText(LOST)).toBeTruthy();
    await turn(requests, 'tre');
    expect(keeps(requests)[3]).toBe(2);
  });

  it('rifare un messaggio sopra la riga la sposta lì', async () => {
    const { requests, server } = setup();
    await renderApp();
    fireEvent.click(toggle('Incognito'));
    await turn(requests, 'uno');
    await turn(requests, 'due');
    server.send = lostAnswer;
    await turn(requests, 'tre');
    server.send = null;
    fireEvent.click(screen.getAllByRole('button', { name: /^Rigenera/ })[1]);
    await waitFor(() => expect(sent(requests)).toHaveLength(4));
    await idle();
    expect(keeps(requests)[3]).toBe(0);
    expect(screen.getByText(LOST)).toBeTruthy();
    await turn(requests, 'quattro');
    expect(keeps(requests)[4]).toBe(2);
  });

  it('un 409 «incognito» si mostra e non si riprova come chat normale', async () => {
    const { requests, server } = setup();
    server.send = () => jsonResponse({ detail: { code: 'incognito' } }, 409);
    await renderApp();
    openThread(/^Prima salvata/);
    await waitFor(() => expect(toggle('Isolata').disabled).toBe(false));
    await turn(requests, 'uno');
    await screen.findAllByText(/Questa conversazione è in incognito: il messaggio non è stato inviato\./);
    expect(sent(requests)).toHaveLength(1);
  });
});

describe('Un indirizzo che la pagina non conosce', () => {
  it('senza elenco e senza messaggi salvati (un incognito dopo il ricaricamento) torna alla pagina iniziale', async () => {
    window.history.replaceState(null, '', '/c/thr-incognito');
    const { requests, server } = setup();
    server.listFails = true;
    render(<App />);
    await waitFor(() => expect(window.location.pathname).toBe('/'));
    expect(sent(requests)).toEqual([]);
  });

  it('finché non è controllato non ci si scrive; poi, con i messaggi salvati, sì', async () => {
    window.history.replaceState(null, '', '/c/thr-1');
    const { requests, server } = setup({ history: { 'thr-1': HISTORY }, voice: true });
    server.listFails = true;
    server.detailsFail = true;
    render(<App />);
    await settle();
    send('da non salvare');
    await settle();
    expect(sent(requests)).toEqual([]);
    expect(box().value).toBe('da non salvare');
    expect(box().placeholder).toBe('Sto controllando la conversazione...');
    expect(screen.queryByRole('button', { name: /^Chiama$/ })).toBeNull();
    expect(toggle('Isolata').disabled).toBe(true);
    chooseLevel('Privati');
    await settle();
    expect(requests.some((r) => r.path.endsWith('/sensitivity'))).toBe(false);
    expect((screen.getByRole('button', { name: 'Invia' }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole('button', { name: /^Attività/ }));
    const panel = within(await screen.findByRole('dialog', { name: 'Attività' }));
    await panel.findByText('Sto controllando la conversazione...');
    expect(panel.queryByRole('button', { name: 'Nuovo lavoro esterno' })).toBeNull();
    fireEvent.click(panel.getByRole('button', { name: 'Chiudi' }));
    server.detailsFail = false;
    await screen.findByText('domanda salvata', {}, { timeout: 8000 });
    await idle();
    send('ora sì');
    await waitFor(() => expect(sent(requests)).toHaveLength(1));
    expect(sent(requests)[0].thread_id).toBe('thr-1');
  }, 15_000);
});

describe('Il livello dei dati', () => {
  it('scelto in una chat nuova non passa a una conversazione esistente', async () => {
    const { requests } = setup({ history: { 'thr-1': HISTORY } });
    await renderApp();
    chooseLevel('Privati');
    openThread(/^Prima salvata/);
    await screen.findByText('domanda salvata');
    await turn(requests, 'uno');
    expect(sent(requests)[0].sensitivity).toBe('public');
  });

  it.each([false, true])('scelto in una chat nuova resta cambiando vista (incognito: %s)', async (incognito) => {
    const { requests } = setup();
    await renderApp();
    if (incognito) fireEvent.click(toggle('Incognito'));
    chooseLevel('Privati');
    if (incognito) await turn(requests, 'uno');
    leaveAndReturn();
    await screen.findByRole('textbox', { name: 'Messaggio' });
    await turn(requests, 'due');
    expect(sent(requests).at(-1)!.sensitivity).toBe('private');
  });
});

describe('Modificare un messaggio senza risposta', () => {
  it('tiene la ricerca web dell\'originale', async () => {
    const { requests } = setup({ history: { 'thr-1': [{ ...HISTORY[0], webSearch: 'off' }] } });
    await renderApp();
    openThread(/^Prima salvata/);
    await screen.findByText('domanda salvata');
    await idle();
    editLastPrompt('corretta');
    await waitFor(() => expect(sent(requests)).toHaveLength(1));
    expect(sent(requests)[0]).toMatchObject({ input: 'corretta', web_search: 'off' });
  });
});
