import { act, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { FormattedMessage } from '../api/chat';
import { chunkedStream, jsonResponse, mockBackend, openSseResponse, sseResponse } from '../test/backend';
import { STREAM_TIMING, useChat } from './useChat';

const THREAD = 't1';
const TIMING = { ...STREAM_TIMING, reconnectDelaysMs: [...STREAM_TIMING.reconnectDelaysMs] };

const finalEvent = (text: string, extra: object = {}) => ({
  type: 'final',
  response: { thread_id: THREAD, mode: 'ask', response: text, ...extra },
});
const user = (content = 'domanda'): FormattedMessage => ({ id: 'u1', sender: 'user', content, timestamp: '10:00' });
const assistant = (content = ''): FormattedMessage => ({ id: 'a1', sender: 'assistant', content, timestamp: '10:00' });
const contents = (messages: FormattedMessage[]) => messages.map((m) => `${m.sender}: ${m.content}`);

/** Stream che consegna i chunk e poi fallisce la lettura, come iOS che chiude la fetch in background. */
function failingStream(chunks: string[], error: unknown) {
  const encoder = new TextEncoder();
  let i = 0;
  return new Response(
    new ReadableStream<Uint8Array>({
      pull(controller) {
        if (i < chunks.length) controller.enqueue(encoder.encode(chunks[i++]));
        else controller.error(error);
      },
    }),
    { headers: { 'Content-Type': 'text/event-stream' } }
  );
}

beforeEach(() => {
  vi.spyOn(console, 'error').mockImplementation(() => {});
  vi.spyOn(console, 'warn').mockImplementation(() => {});
  Object.assign(STREAM_TIMING, TIMING, { reconnectDelaysMs: [0, 5, 5, 5], watchdogTickMs: 10 });
});
afterEach(() => {
  Object.assign(STREAM_TIMING, TIMING);
  vi.restoreAllMocks();
});

async function renderChat(currentThreadId: string | null = THREAD, onThreadCreated?: (id: string, text: string) => void, onTurnFinished?: (id: string) => void) {
  const hook = renderHook(() => useChat(currentThreadId, onThreadCreated, onTurnFinished));
  await waitFor(() => expect(hook.result.current.isLoadingChat).toBe(false));
  return hook;
}

/** Uno storico che cambia da una lettura all'altra: la prima (apertura) è vuota, le successive sono quelle date. */
function detailsSequence(...reads: Array<object | (() => Response)>) {
  let n = 0;
  return () => {
    const read = reads[Math.min(n++, reads.length - 1)];
    return typeof read === 'function' ? read() : jsonResponse(read);
  };
}

describe('useChat — riaggancio dello stream (ISS-48)', () => {
  it('un read() che rigetta con TypeError("Load failed") non chiude il turno: ci si riaggancia, senza messaggio di errore', async () => {
    const { requests } = mockBackend({
      [`GET /v1/threads/${THREAD}`]: detailsSequence(
        { thread_id: THREAD, messages: [] },
        { thread_id: THREAD, is_active: true, messages: [user(), assistant('parz')] }
      ),
      'POST /v1/invoke_stream': () =>
        failingStream(['data: {"type":"content","delta":"parz"}\n\n'], new TypeError('Load failed')),
      [`GET /v1/threads/${THREAD}/stream`]: () =>
        sseResponse([{ type: 'sync', content: 'parziale e il resto' }, finalEvent('Risposta completa'), '[DONE]']),
    });
    const { result } = await renderChat();

    await act(() => result.current.handleSendMessage('domanda', { execute: true }));

    expect(result.current.chatError).toBeNull();
    expect(contents(result.current.currentMessages)).toEqual(['user: domanda', 'assistant: Risposta completa']);
    expect(result.current.currentMessages.some((m) => m.isError)).toBe(false);
    expect(result.current.isLoadingChat).toBe(false);
    // L'aggancio passa dallo storico (is_active) e dallo stream del thread
    expect(requests.filter((r) => r.path === `/v1/threads/${THREAD}`)).toHaveLength(2);
    expect(requests.some((r) => r.path === `/v1/threads/${THREAD}/stream`)).toBe(true);
  });

  it('uno stream che finisce senza `final` fa rileggere la conversazione, che ha la risposta salvata', async () => {
    mockBackend({
      [`GET /v1/threads/${THREAD}`]: detailsSequence(
        { thread_id: THREAD, messages: [] },
        { thread_id: THREAD, is_active: false, messages: [user(), assistant('Risposta salvata')] }
      ),
      'POST /v1/invoke_stream': () => sseResponse([{ type: 'content', delta: 'parz' }, '[DONE]']),
    });
    const { result } = await renderChat();

    await act(() => result.current.handleSendMessage('domanda', { execute: true }));

    expect(contents(result.current.currentMessages)).toEqual(['user: domanda', 'assistant: Risposta salvata']);
    expect(result.current.chatError).toBeNull();
    expect(result.current.isLoadingChat).toBe(false);
  });

  it('il messaggio in corso resta con "Riconnessione…" finché il backend non risponde, poi ci si riaggancia', async () => {
    STREAM_TIMING.reconnectDelaysMs = [0, 300];
    let reads = 0;
    mockBackend({
      [`GET /v1/threads/${THREAD}`]: () => {
        reads += 1;
        if (reads === 1) return jsonResponse({ thread_id: THREAD, messages: [] });
        if (reads === 2) return jsonResponse({ detail: 'down' }, 502); // il backend si sta riavviando
        return jsonResponse({ thread_id: THREAD, is_active: false, messages: [user(), assistant('Fatto')] });
      },
      'POST /v1/invoke_stream': () => failingStream([], new TypeError('Load failed')),
    });
    const { result } = await renderChat();

    let sending: Promise<void> = Promise.resolve();
    act(() => {
      sending = result.current.handleSendMessage('domanda', { execute: true });
    });
    await waitFor(() => expect(result.current.currentMessages.at(-1)?.reconnecting).toBe(true));
    expect(result.current.isLoadingChat).toBe(true);
    await act(() => sending);

    expect(contents(result.current.currentMessages)).toEqual(['user: domanda', 'assistant: Fatto']);
    expect(result.current.currentMessages.at(-1)?.reconnecting).toBeUndefined();
    expect(reads).toBe(3);
  });

  it('dopo troppi tentativi a vuoto si rinuncia con un avviso, senza perdere il messaggio', async () => {
    STREAM_TIMING.reconnectDelaysMs = [0];
    STREAM_TIMING.maxReconnects = 2;
    let reads = 0;
    mockBackend({
      [`GET /v1/threads/${THREAD}`]: () => (++reads === 1 ? jsonResponse({ thread_id: THREAD, messages: [] }) : jsonResponse({ detail: 'down' }, 503)),
      'POST /v1/invoke_stream': () => failingStream([], new TypeError('Load failed')),
    });
    const { result } = await renderChat();

    await act(() => result.current.handleSendMessage('domanda', { execute: true }));

    expect(result.current.chatError).toMatch(/Connessione persa/);
    expect(result.current.isLoadingChat).toBe(false);
    expect(result.current.currentMessages.at(-1)?.reconnecting).toBe(false);
    expect(reads).toBe(3);
  });

  it('un ApiError e un evento `error` restano errori veri: nessun riaggancio', async () => {
    const { requests } = mockBackend({
      [`GET /v1/threads/${THREAD}`]: () => jsonResponse({ thread_id: THREAD, messages: [] }),
      'POST /v1/invoke_stream': () => sseResponse([{ type: 'error', error: 'LLM non disponibile' }]),
    });
    const { result } = await renderChat();
    await act(() => result.current.handleSendMessage('ciao', { execute: true }));
    expect(result.current.chatError).toBe("Errore dell'API: LLM non disponibile");
    expect(requests.filter((r) => r.path === `/v1/threads/${THREAD}`)).toHaveLength(1);
  });

  it('vale anche per la ripresa dopo un\'approvazione: lo stream cade, ci si riaggancia', async () => {
    const { requests } = mockBackend({
      [`GET /v1/threads/${THREAD}`]: detailsSequence(
        { thread_id: THREAD, messages: [{ id: 'a1', sender: 'assistant', content: 'Confermi?', timestamp: '10:00', approval_required: true, request_id: 'apr_1' }] },
        { thread_id: THREAD, is_active: true, messages: [{ id: 'a1', sender: 'assistant', content: 'Confermi?', timestamp: '10:00', approval_required: true, request_id: 'apr_1' }, assistant('')] }
      ),
      [`GET /v1/threads/${THREAD}/stream`]: detailsSequence(
        () => failingStream([], new TypeError('Load failed')),
        () => sseResponse([finalEvent('Fatto.'), '[DONE]'])
      ),
    });
    const { result } = await renderChat();

    await act(() => result.current.handleApprovalResolved('apr_1', 'approve', { request_id: 'apr_1', status: 'approved', resumed: true, thread_id: THREAD }));

    expect(result.current.currentMessages.at(-1)?.content).toBe('Fatto.');
    expect(result.current.chatError).toBeNull();
    expect(requests.filter((r) => r.path === `/v1/threads/${THREAD}/stream`)).toHaveLength(2);
  });

  it('la rigenerazione con lo stream caduto si riaggancia anch\'essa', async () => {
    mockBackend({
      [`GET /v1/threads/${THREAD}`]: detailsSequence(
        { thread_id: THREAD, messages: [user(), { ...assistant('vecchia'), id: 'a1' }] },
        { thread_id: THREAD, is_active: false, messages: [user(), { ...assistant('nuova'), id: 'a1' }] }
      ),
      'POST /v1/invoke_stream': () => failingStream([], new TypeError('network error')),
    });
    const { result } = await renderChat();
    await waitFor(() => expect(result.current.currentMessages).toHaveLength(2));

    await act(() => result.current.handleRegenerateMessage('a1'));

    expect(result.current.currentMessages[1].content).toBe('nuova');
    expect(result.current.chatError).toBeNull();
  });
});

describe('useChat — stream fermo e pagina in background', () => {
  /** Un turno che invia un po' di testo e poi tace; la lettura fallisce solo se la richiesta viene annullata. */
  function stalledBackend() {
    const signals: AbortSignal[] = [];
    const backend = mockBackend({
      [`GET /v1/threads/${THREAD}`]: detailsSequence(
        { thread_id: THREAD, messages: [] },
        { thread_id: THREAD, is_active: true, messages: [user(), assistant('parz')] }
      ),
      'POST /v1/invoke_stream': (_req, init) => {
        signals.push(init!.signal!);
        return openSseResponse([{ type: 'content', delta: 'parz' }], init?.signal);
      },
      [`GET /v1/threads/${THREAD}/stream`]: () => sseResponse([{ type: 'sync', content: 'parziale' }, finalEvent('Fatto dopo il riaggancio'), '[DONE]']),
    });
    return { ...backend, signals };
  }

  const setVisible = (state: 'visible' | 'hidden') =>
    Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => state });
  afterEach(() => setVisible('visible'));

  it('tornando visibile dopo troppo tempo senza byte, abort e riaggancio', async () => {
    STREAM_TIMING.stallMs = 10_000;
    STREAM_TIMING.watchdogTickMs = 60_000;
    const { signals, requests } = stalledBackend();
    const { result } = await renderChat();

    let sending: Promise<void> = Promise.resolve();
    act(() => {
      sending = result.current.handleSendMessage('domanda', { execute: true });
    });
    await waitFor(() => expect(result.current.currentMessages.at(-1)?.content).toBe('parz'));

    // Il browser era in background: nessun byte da più di stallMs
    const real = Date.now();
    vi.spyOn(Date, 'now').mockReturnValue(real + 11_000);
    setVisible('visible');
    act(() => {
      document.dispatchEvent(new Event('visibilitychange'));
    });
    await act(() => sending);

    expect(signals[0].aborted).toBe(true);
    expect(result.current.currentMessages.at(-1)?.content).toBe('Fatto dopo il riaggancio');
    expect(result.current.chatError).toBeNull();
    expect(requests.some((r) => r.path === `/v1/threads/${THREAD}/stream`)).toBe(true);
  });

  it('tornando visibile con lo stream appena vivo non si tocca nulla', async () => {
    STREAM_TIMING.stallMs = 10_000;
    STREAM_TIMING.watchdogTickMs = 60_000;
    const { signals } = stalledBackend();
    const { result } = await renderChat();
    act(() => {
      void result.current.handleSendMessage('domanda', { execute: true });
    });
    await waitFor(() => expect(result.current.currentMessages.at(-1)?.content).toBe('parz'));

    act(() => {
      document.dispatchEvent(new Event('visibilitychange'));
    });

    expect(signals[0].aborted).toBe(false);
    expect(result.current.isLoadingChat).toBe(true);
  });

  it('pageshow da cache (persisted) riprende lo stream anche se non è fermo da molto', async () => {
    STREAM_TIMING.stallMs = 10_000;
    STREAM_TIMING.watchdogTickMs = 60_000;
    const { signals } = stalledBackend();
    const { result } = await renderChat();
    let sending: Promise<void> = Promise.resolve();
    act(() => {
      sending = result.current.handleSendMessage('domanda', { execute: true });
    });
    await waitFor(() => expect(result.current.currentMessages.at(-1)?.content).toBe('parz'));

    act(() => {
      window.dispatchEvent(Object.assign(new Event('pageshow'), { persisted: false }));
    });
    expect(signals[0].aborted).toBe(false);
    act(() => {
      window.dispatchEvent(Object.assign(new Event('pageshow'), { persisted: true }));
    });
    await act(() => sending);

    expect(signals[0].aborted).toBe(true);
    expect(result.current.currentMessages.at(-1)?.content).toBe('Fatto dopo il riaggancio');
  });

  it('con la pagina visibile, lo stream senza byte oltre la soglia (nemmeno il battito) viene ripreso dal controllo', async () => {
    STREAM_TIMING.stallMs = 50;
    STREAM_TIMING.watchdogTickMs = 10;
    const { signals } = stalledBackend();
    const { result } = await renderChat();

    await act(() => result.current.handleSendMessage('domanda', { execute: true }));

    expect(signals[0].aborted).toBe(true);
    expect(result.current.currentMessages.at(-1)?.content).toBe('Fatto dopo il riaggancio');
  });

  it('un `: ping` conta come attività: lo stream col solo battito non viene interrotto', async () => {
    STREAM_TIMING.stallMs = 80;
    STREAM_TIMING.watchdogTickMs = 10;
    let stream: ReturnType<typeof openSseResponse> | undefined;
    const signals: AbortSignal[] = [];
    mockBackend({
      [`GET /v1/threads/${THREAD}`]: () => jsonResponse({ thread_id: THREAD, messages: [] }),
      'POST /v1/invoke_stream': (_req, init) => {
        signals.push(init!.signal!);
        stream = openSseResponse([{ type: 'content', delta: 'x' }], init?.signal);
        return stream;
      },
    });
    const { result } = await renderChat();
    let sending: Promise<void> = Promise.resolve();
    act(() => {
      sending = result.current.handleSendMessage('domanda', { execute: true });
    });
    // Ogni 5 ms: con i 50 di base il primo ping arriverebbe oltre `stallMs`
    await waitFor(() => expect(stream).toBeDefined(), { interval: 5 });

    for (let i = 0; i < 5; i++) {
      await act(() => new Promise((r) => setTimeout(r, 40)));
      stream!.push([': ping']);
    }
    expect(signals[0].aborted).toBe(false);

    stream!.push([finalEvent('Fine'), '[DONE]']);
    await act(() => sending);
    expect(result.current.currentMessages.at(-1)?.content).toBe('Fine');
  });
});

describe('useChat — piano in esecuzione (ISS-34)', () => {
  const plan = (status: string) => ({
    plan_steps: ['Riserva un IP'],
    plan_structure: { nodes: [{ id: '1', tool_name: 'allocate_ip', description: 'Riserva un IP', status }] },
  });
  const nodeStatus = (m?: FormattedMessage) => m?.plan_structure?.nodes?.[0]?.status;

  it('dopo una ricarica a metà piano lo `sync` porta il piano e gli eventi `plan` ne aggiornano lo stato', async () => {
    let stream!: ReturnType<typeof openSseResponse>;
    mockBackend({
      [`GET /v1/threads/${THREAD}`]: () => jsonResponse({ thread_id: THREAD, messages: [user()], is_active: true }),
      [`GET /v1/threads/${THREAD}/stream`]: (_req, init) =>
        (stream = openSseResponse([{ type: 'sync', content: '', ...plan('running') }], init?.signal)),
    });
    const { result } = renderHook(() => useChat(THREAD));

    await waitFor(() => expect(nodeStatus(result.current.currentMessages.at(-1))).toBe('running'));
    act(() => stream.push([{ type: 'plan', ...plan('success') }]));
    await waitFor(() => expect(nodeStatus(result.current.currentMessages.at(-1))).toBe('success'));
    expect(result.current.currentMessages.at(-1)?.plan_steps).toEqual(['Riserva un IP']);
    expect(result.current.diagnostics.activePlanStructure?.nodes?.[0]?.status).toBe('success');
  });
});

describe('useChat — approvazione durante il turno (ISS-35)', () => {
  const pending = {
    tool_name: 'stop_container',
    arguments: { vmid: 1 },
    message: 'Confermi?',
    request_id: 'apr_1',
    command_preview: 'pct stop 1',
    expires_at: '2030-01-01T00:00:00+00:00',
  };
  const step = { tool_name: 'stop_container', args: { vmid: 1 }, approval_required: true, request_id: 'apr_1' };

  async function attached(events: Array<object | string>) {
    let stream!: ReturnType<typeof openSseResponse>;
    mockBackend({
      [`GET /v1/threads/${THREAD}`]: () => jsonResponse({ thread_id: THREAD, messages: [user()], is_active: true }),
      [`GET /v1/threads/${THREAD}/stream`]: (_req, init) => (stream = openSseResponse(events, init?.signal)),
    });
    const hook = renderHook(() => useChat(THREAD));
    await waitFor(() => expect(hook.result.current.currentMessages.at(-1)?.request_id).toBe('apr_1'));
    return { ...hook, push: (more: object[]) => stream.push(more) };
  }
  const requests = (m?: FormattedMessage) => m?.execution_trace?.filter((t) => t.request_id === 'apr_1') ?? [];

  it('l\'evento `approval_required` mette la richiesta sul messaggio prima del `final`, che la porta una volta sola', async () => {
    const { result, push } = await attached([{ type: 'sync', content: '' }, { type: 'approval_required', ...pending }]);
    const message = () => result.current.currentMessages.at(-1);
    expect(message()).toMatchObject({ approval_required: true, approval_prompt: 'Confermi?', command_preview: 'pct stop 1' });
    expect(requests(message())).toMatchObject([step]);

    act(() => push([finalEvent('Confermi?', { approval_required: true, request_id: 'apr_1', execution_trace: [step] })]));
    await waitFor(() => expect(message()?.content).toBe('Confermi?'));
    expect(requests(message())).toHaveLength(1);
    expect(result.current.currentMessages.filter((m) => m.approval_required)).toHaveLength(1);
  });

  it('chi si aggancia dopo l\'evento la trova nello `sync`, e un secondo evento non la raddoppia', async () => {
    const earlier = { step_id: 1, tool_name: 'list_containers', ok: true };
    const { result, push } = await attached([{ type: 'sync', content: '', execution_trace: [earlier], approval: pending }]);
    act(() => push([{ type: 'approval_required', ...pending }, { type: 'content', delta: 'x' }]));
    const message = () => result.current.currentMessages.at(-1);
    await waitFor(() => expect(message()?.content).toBe('x'));
    expect(message()?.execution_trace).toMatchObject([earlier, step]);
    expect(message()?.execution_trace).toHaveLength(2);
  });
});

describe('useChat — eventi dello stream', () => {
  async function turnWith(events: Array<object | string>) {
    mockBackend({
      [`GET /v1/threads/${THREAD}`]: () => jsonResponse({ thread_id: THREAD, messages: [] }),
      'POST /v1/invoke_stream': (_req, init) => openSseResponse(events, init?.signal),
    });
    const hook = await renderChat();
    act(() => {
      void hook.result.current.handleSendMessage('domanda', { execute: true });
    });
    return hook;
  }

  it('`mode` aggiorna la modalità del messaggio e la diagnostica mentre il turno lavora', async () => {
    const { result } = await turnWith([{ type: 'mode', mode: 'ask' }, { type: 'content', delta: 'ciao' }]);
    await waitFor(() => expect(result.current.currentMessages.at(-1)?.mode).toBe('ask'));
    expect(result.current.diagnostics.activeMode).toBe('ask');
    expect(result.current.isLoadingChat).toBe(true);
  });

  it('`content_reset` svuota il testo già arrivato e lascia il ragionamento', async () => {
    const { result } = await turnWith([
      { type: 'reasoning', delta: 'penso' },
      { type: 'content', delta: 'testo da scartare' },
      { type: 'content_reset' },
      { type: 'content', delta: 'nuovo' },
    ]);
    await waitFor(() => expect(result.current.currentMessages.at(-1)?.content).toBe('nuovo'));
    expect(result.current.currentMessages.at(-1)?.reasoning_content).toBe('penso');
  });

  it('`progress` è la nota sotto l\'indicatore di attesa: resta dopo il `content_reset` e la toglie il testo che segue', async () => {
    const { result } = await turnWith([
      { type: 'content', delta: 'Guardo il calendario.' },
      { type: 'content_reset' },
      { type: 'progress', text: 'Guardo il calendario.', index: 1 },
    ]);
    await waitFor(() => expect(result.current.currentMessages.at(-1)?.liveNote).toBe('Guardo il calendario.'));
    // La nota non è la risposta: il testo del messaggio è vuoto
    expect(result.current.currentMessages.at(-1)?.content).toBe('');
  });

  it('il testo che arriva dopo la nota (la risposta) la toglie', async () => {
    const { result } = await turnWith([
      { type: 'progress', text: 'Guardo il calendario.', index: 1 },
      { type: 'step', phase: 'end', index: 1, tool: 'list_events', ok: true, note: 'Guardo il calendario.' },
      { type: 'content', delta: 'Domani hai una riunione.' },
    ]);
    await waitFor(() => expect(result.current.currentMessages.at(-1)?.content).toBe('Domani hai una riunione.'));
    expect(result.current.currentMessages.at(-1)?.liveNote).toBeUndefined();
  });

  it('lo snapshot `sync` riporta la nota a chi si riaggancia', async () => {
    const { result } = await turnWith([{ type: 'sync', content: '', progress_note: 'Cerco nel calendario.' }]);
    await waitFor(() => expect(result.current.currentMessages.at(-1)?.liveNote).toBe('Cerco nel calendario.'));
  });

  it('`step` mostra il tool in corso e lo toglie a passo finito', async () => {
    mockBackend({
      [`GET /v1/threads/${THREAD}`]: () => jsonResponse({ thread_id: THREAD, messages: [] }),
      'POST /v1/invoke_stream': (_req, init) => openSseResponse([{ type: 'step', phase: 'start', index: 1, tool: 'web_search' }], init?.signal),
    });
    const { result } = await renderChat();
    act(() => {
      void result.current.handleSendMessage('domanda', { execute: true });
    });
    await waitFor(() => expect(result.current.currentMessages.at(-1)?.liveStep).toEqual({ tool: 'web_search', summary: undefined }));
  });

  it('`step` con phase end azzera il passo', async () => {
    const { result } = await turnWith([
      { type: 'step', phase: 'start', index: 1, tool: 'web_search' },
      { type: 'step', phase: 'end', index: 1, tool: 'web_search', ok: true, summary: 'ok' },
      { type: 'content', delta: 'x' },
    ]);
    await waitFor(() => expect(result.current.currentMessages.at(-1)?.content).toBe('x'));
    expect(result.current.currentMessages.at(-1)?.liveStep).toBeUndefined();
  });

  it('`status` paused/running di un altro dispositivo si riflette nella pausa', async () => {
    mockBackend({
      [`GET /v1/threads/${THREAD}`]: () => jsonResponse({ thread_id: THREAD, messages: [] }),
      'POST /v1/invoke_stream': (_req, init) => {
        const stream = openSseResponse([{ type: 'status', status: 'paused' }], init?.signal);
        (globalThis as any).__stream = stream;
        return stream;
      },
    });
    const { result } = await renderChat();
    act(() => {
      void result.current.handleSendMessage('domanda', { execute: true });
    });
    await waitFor(() => expect(result.current.isPaused).toBe(true));
    act(() => (globalThis as any).__stream.push([{ type: 'status', status: 'running' }]));
    await waitFor(() => expect(result.current.isPaused).toBe(false));
  });

  it('il titolo generato del `final` va nell\'intestazione e il turno avvisa chi legge l\'elenco', async () => {
    const onTurnFinished = vi.fn();
    mockBackend({
      [`GET /v1/threads/${THREAD}`]: () => jsonResponse({ thread_id: THREAD, messages: [] }),
      'POST /v1/invoke_stream': () => sseResponse([finalEvent('Risposta', { thread_title: 'Backup del NAS' }), '[DONE]']),
    });
    const { result } = await renderChat(THREAD, undefined, onTurnFinished);

    await act(() => result.current.handleSendMessage('domanda', { execute: true }));

    expect(result.current.currentThreadTitle).toBe('Backup del NAS');
    expect(onTurnFinished).toHaveBeenCalledWith(THREAD);
  });

  it('il titolo di un turno finito in un\'altra conversazione non finisce nell\'intestazione di questa', async () => {
    mockBackend({
      [`GET /v1/threads/${THREAD}`]: () => jsonResponse({ thread_id: THREAD, messages: [] }),
      'GET /v1/threads/t2': () => jsonResponse({ thread_id: 't2', messages: [] }),
      'POST /v1/invoke_stream': (_req, init) => {
        const stream = openSseResponse([{ type: 'content', delta: 'x' }], init?.signal);
        (globalThis as any).__stream = stream;
        return stream;
      },
    });
    const { result, rerender } = renderHook(({ id }) => useChat(id), { initialProps: { id: THREAD } });
    await waitFor(() => expect(result.current.isLoadingChat).toBe(false));
    let sending: Promise<void> = Promise.resolve();
    act(() => {
      sending = result.current.handleSendMessage('domanda', { execute: true });
    });
    await waitFor(() => expect(result.current.currentMessages.at(-1)?.content).toBe('x'));
    rerender({ id: 't2' });

    await act(async () => {
      (globalThis as any).__stream.push([finalEvent('Fine', { thread_title: 'Titolo di t1' }), '[DONE]']);
      await sending;
    });

    expect(result.current.currentThreadTitle).toBeNull();
  });

  it('la diagnostica si azzera all\'inizio di ogni turno e non porta quella del turno prima', async () => {
    let turn = 0;
    mockBackend({
      [`GET /v1/threads/${THREAD}`]: () => jsonResponse({ thread_id: THREAD, messages: [] }),
      'POST /v1/invoke_stream': (_req, init) => {
        turn += 1;
        if (turn === 1) return sseResponse([finalEvent('Uno', { tool_used: 'list_containers', mode: 'act' }), '[DONE]']);
        return openSseResponse([{ type: 'content', delta: 'due' }], init?.signal);
      },
    });
    const { result } = await renderChat();
    await act(() => result.current.handleSendMessage('uno', { execute: true }));
    expect(result.current.diagnostics).toMatchObject({ activeTool: 'list_containers', activeMode: 'act' });

    act(() => {
      void result.current.handleSendMessage('due', { execute: true });
    });
    await waitFor(() => expect(result.current.currentMessages.at(-1)?.content).toBe('due'));

    expect(result.current.diagnostics).toEqual({});
  });
});

describe('useChat — approvazioni dal pannello (ISS-49a)', () => {
  const card = { id: 'a1', sender: 'assistant' as const, content: 'Confermi?', timestamp: '10:00', approval_required: true, request_id: 'apr_1' };

  it('la risposta {resumed, thread_id} del pannello porta all\'aggancio, e la scheda risulta decisa senza mutare lo stato', async () => {
    const original = Object.freeze({ ...card });
    const { requests } = mockBackend({
      [`GET /v1/threads/${THREAD}`]: () => jsonResponse({ thread_id: THREAD, messages: [original] }),
      [`GET /v1/threads/${THREAD}/stream`]: () => sseResponse([{ type: 'content', delta: 'Fatt' }, finalEvent('Fatto.'), '[DONE]']),
    });
    const { result } = await renderChat();
    const before = result.current.currentMessages[0];

    await act(() => result.current.handleApprovalResolved('apr_1', 'approve', { request_id: 'apr_1', status: 'approved', resumed: true, thread_id: THREAD }));

    expect(requests.some((r) => r.path === `/v1/threads/${THREAD}/stream`)).toBe(true);
    expect(result.current.currentMessages[0]).toMatchObject({ id: 'a1', approval_resolved: true, approval_action: 'approve' });
    // Un oggetto nuovo: il precedente non è stato toccato
    expect(result.current.currentMessages[0]).not.toBe(before);
    expect(before.approval_resolved).toBeUndefined();
    expect(result.current.currentMessages.at(-1)?.content).toBe('Fatto.');
  });

  it('una decisione che non riprende il turno segna la scheda e rilegge lo storico', async () => {
    const { requests } = mockBackend({
      [`GET /v1/threads/${THREAD}`]: () => jsonResponse({ thread_id: THREAD, messages: [card] }),
    });
    const { result } = await renderChat();

    await act(() => result.current.handleApprovalResolved('apr_1', 'deny', { request_id: 'apr_1', status: 'denied' }));

    expect(requests.filter((r) => r.path === `/v1/threads/${THREAD}`)).toHaveLength(2);
  });
});

describe('useChat — coda e stop (ISS-60)', () => {
  const queuedEvent = { type: 'queued', thread_id: THREAD, queue_id: 'q1', position: 1 };

  it('`queued` nell\'invio normale: via le bolle ottimistiche, coda visibile, il turno accodato viene seguito', async () => {
    let details = 0;
    const { requests } = mockBackend({
      [`GET /v1/threads/${THREAD}`]: () => {
        details += 1;
        if (details === 1) return jsonResponse({ thread_id: THREAD, messages: [] });
        // Il turno che ha fatto accodare il messaggio (fermato da poco) sta finendo, poi parte la coda
        return jsonResponse({
          thread_id: THREAD,
          is_active: true,
          messages: [user('prima'), assistant('')],
          queued: [{ queue_id: 'q1', task: 'dopo', created_at: '2026-12-06T10:00:00Z', images: 0 }],
        });
      },
      'POST /v1/invoke_stream': () => sseResponse([queuedEvent, '[DONE]']),
      [`GET /v1/threads/${THREAD}/stream`]: () => sseResponse([finalEvent('Fatto'), '[DONE]']),
    });
    const { result } = await renderChat();

    await act(() => result.current.handleSendMessage('dopo', { execute: true }));

    expect(result.current.currentMessages.some((m) => m.content === 'dopo')).toBe(false);
    expect(result.current.queuedMessages.map((q) => [q.queue_id, q.task])).toEqual([['q1', 'dopo']]);
    expect(result.current.chatError).toBeNull();
    // Il thread è stato riletto e seguito: non resta una bolla vuota
    expect(requests.some((r) => r.path === `/v1/threads/${THREAD}/stream`)).toBe(true);
    expect(result.current.currentMessages.at(-1)?.content).toBe('Fatto');
    expect(result.current.currentMessages.every((m) => m.sender !== 'assistant' || m.content !== '')).toBe(true);
  });

  it('con un altro turno già in corso, il messaggio che non viene accodato ma parte subito è seguito, anche con uno `step` per primo', async () => {
    let first: ReturnType<typeof openSseResponse> | undefined;
    const signals: AbortSignal[] = [];
    let posts = 0;
    const { requests } = mockBackend({
      [`GET /v1/threads/${THREAD}`]: detailsSequence(
        { thread_id: THREAD, messages: [] },
        { thread_id: THREAD, is_active: true, messages: [user('uno'), assistant(''), user('due'), assistant('')] }
      ),
      'POST /v1/invoke_stream': (_req, init) => {
        posts += 1;
        signals.push(init!.signal!);
        if (posts === 1) {
          first = openSseResponse([{ type: 'content', delta: 'x' }], init?.signal);
          return first;
        }
        // Il turno di "due" è partito subito: il primo evento non è `queued`
        return openSseResponse([{ type: 'step', phase: 'start', tool: 'web_search' }, { type: 'content', delta: 'y' }], init?.signal);
      },
      [`GET /v1/threads/${THREAD}/stream`]: () => sseResponse([finalEvent('Risposta a due'), '[DONE]']),
    });
    const { result } = await renderChat();
    let sending: Promise<void> = Promise.resolve();
    act(() => {
      sending = result.current.handleSendMessage('uno', { execute: true });
    });
    await waitFor(() => expect(result.current.currentMessages.at(-1)?.content).toBe('x'));

    await act(() => result.current.handleSendMessage('due', { execute: true }));
    // `submit` ha letto un solo evento e ha chiuso la propria richiesta
    expect(signals[1].aborted).toBe(true);
    expect(result.current.queuedMessages).toEqual([]);

    await act(async () => {
      first!.push([finalEvent('Risposta a uno'), '[DONE]']);
      await sending;
    });
    // Finito il turno in corso, il thread viene riletto e si segue il turno nuovo
    await waitFor(() => expect(result.current.currentMessages.at(-1)?.content).toBe('Risposta a due'));
    expect(requests.some((r) => r.path === `/v1/threads/${THREAD}/stream`)).toBe(true);
  });

  it('"Interrompi" ferma il turno della conversazione che si vede, non quello di un\'altra', async () => {
    const signals: Record<string, AbortSignal> = {};
    const stops: string[] = [];
    mockBackend({
      [`GET /v1/threads/${THREAD}`]: () => jsonResponse({ thread_id: THREAD, messages: [] }),
      'GET /v1/threads/t2': () => jsonResponse({ thread_id: 't2', messages: [{ ...card2() }] }),
      'POST /v1/invoke_stream': (_req, init) => {
        signals[THREAD] = init!.signal!;
        return openSseResponse([{ type: 'content', delta: 'x' }], init?.signal);
      },
      'GET /v1/threads/t2/stream': (_req, init) => {
        signals.t2 = init!.signal!;
        return openSseResponse([{ type: 'content', delta: 'y' }], init?.signal);
      },
      'POST /v1/chat/stop': (req) => {
        stops.push(req.body.thread_id);
        return jsonResponse({ stopped: true });
      },
    });
    const { result } = await renderChat();
    act(() => {
      void result.current.handleSendMessage('lungo', { execute: true });
    });
    await waitFor(() => expect(signals[THREAD]).toBeDefined());

    // Un'approvazione di un'altra conversazione riprende mentre questa trasmette
    act(() => {
      void result.current.handleApprovalResolved('apr_2', 'approve', { request_id: 'apr_2', status: 'approved', resumed: true, thread_id: 't2' });
    });
    await waitFor(() => expect(signals.t2).toBeDefined());

    await act(() => result.current.handleStop());

    expect(signals[THREAD].aborted).toBe(true);
    expect(signals.t2.aborted).toBe(false);
    expect(stops).toEqual([THREAD]);
  });
});

function card2(): FormattedMessage {
  return { id: 'c2', sender: 'assistant', content: 'Confermi?', timestamp: '10:00', approval_required: true, request_id: 'apr_2' };
}

// Evita che il testo di un chunk non terminato resti in sospeso tra un test e l'altro
void chunkedStream;
