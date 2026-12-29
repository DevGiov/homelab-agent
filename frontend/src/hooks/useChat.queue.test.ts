import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { jsonResponse, mockBackend, openSseResponse, sseResponse } from '../test/backend';
import { useChat } from './useChat';

const THREAD = 't1';
const queuedEvent = (id = 'q1', position = 1) => ({ type: 'queued', thread_id: THREAD, queue_id: id, position });
const queuedItem = (id: string, task: string) => ({ queue_id: id, task, created_at: '2026-11-30T10:00:00Z', images: 0 });

/** Il primo POST resta aperto finché non si chiama `finish`; i successivi rispondono `queued`. */
function setupBusy(extra: Record<string, any> = {}) {
  let finish: (r: Response) => void = () => {};
  let posts = 0;
  const backend = mockBackend({
    [`GET /v1/threads/${THREAD}`]: () => jsonResponse({ thread_id: THREAD, messages: [] }),
    'POST /v1/invoke_stream': () => {
      posts += 1;
      if (posts === 1) return new Promise<Response>((resolve) => (finish = resolve));
      return sseResponse([queuedEvent(`q${posts - 1}`, posts - 1), '[DONE]']);
    },
    ...extra,
  });
  return { ...backend, finish: (r: Response) => finish(r) };
}

async function renderBusy() {
  const hook = renderHook(() => useChat(THREAD));
  await waitFor(() => expect(hook.result.current.isLoadingChat).toBe(false));
  return hook;
}

beforeEach(() => {
  vi.spyOn(console, 'error').mockImplementation(() => {});
  vi.spyOn(console, 'warn').mockImplementation(() => {});
});

describe('useChat — coda dei messaggi', () => {
  it('un messaggio mandato durante un turno va in coda e non entra nella conversazione', async () => {
    const { requests, finish } = setupBusy();
    const { result } = await renderBusy();
    let first: Promise<void> = Promise.resolve();
    act(() => {
      first = result.current.handleSendMessage('uno', { execute: true });
    });
    await waitFor(() => expect(result.current.isLoadingChat).toBe(true));

    await act(() => result.current.handleSendMessage('due', { execute: true, mode: 'act' }));

    expect(result.current.queuedMessages.map((q) => [q.queue_id, q.task])).toEqual([['q1', 'due']]);
    expect(result.current.currentMessages.map((m) => m.content)).toEqual(['uno', '']);
    const posts = requests.filter((r) => r.path === '/v1/invoke_stream');
    expect(posts[1].body).toMatchObject({ input: 'due', thread_id: THREAD, force_mode: 'act' });
    expect(result.current.isLoadingChat).toBe(true);

    await act(async () => {
      finish(sseResponse([{ type: 'final', response: { thread_id: THREAD, mode: 'chat', response: 'fatto' } }, '[DONE]']));
      await first;
    });
  });

  it('dopo una ricarica le bolle in coda vengono da `queued` del thread', async () => {
    mockBackend({
      [`GET /v1/threads/${THREAD}`]: () => jsonResponse({ thread_id: THREAD, messages: [], queued: [queuedItem('qa', 'in attesa')] }),
    });
    const { result } = await renderBusy();
    expect(result.current.queuedMessages.map((q) => q.task)).toEqual(['in attesa']);
  });

  it('togliere un messaggio chiama DELETE e toglie la bolla, anche su 404 (già partito)', async () => {
    let deleteStatus = 204;
    const { requests } = mockBackend({
      [`GET /v1/threads/${THREAD}`]: () =>
        jsonResponse({ thread_id: THREAD, messages: [], queued: [queuedItem('qa', 'uno'), queuedItem('qb', 'due')] }),
      [`DELETE /v1/threads/${THREAD}/queue/qa`]: () =>
        deleteStatus === 204 ? new Response(null, { status: 204 }) : jsonResponse({ detail: { code: 'not_queued' } }, 404),
      [`DELETE /v1/threads/${THREAD}/queue/qb`]: () => jsonResponse({ detail: { code: 'not_queued' } }, 404),
    });
    const { result } = await renderBusy();

    await act(() => result.current.handleRemoveQueued('qa'));
    expect(result.current.queuedMessages.map((q) => q.queue_id)).toEqual(['qb']);
    await act(() => result.current.handleRemoveQueued('qb'));
    expect(result.current.queuedMessages).toEqual([]);
    expect(result.current.chatError).toBeNull();
    expect(requests.filter((r) => r.method === 'DELETE').map((r) => r.path)).toEqual([
      `/v1/threads/${THREAD}/queue/qa`,
      `/v1/threads/${THREAD}/queue/qb`,
    ]);
    expect(deleteStatus).toBe(204);
  });

  it('con `queued_next` la UI rilegge la cronologia e si aggancia al turno nuovo, riprovando finché è attivo', async () => {
    let reads = 0;
    const { requests } = mockBackend({
      [`GET /v1/threads/${THREAD}`]: () => {
        reads += 1;
        // 1: apertura; 2: turno non ancora partito; 3: turno partito
        if (reads === 1) return jsonResponse({ thread_id: THREAD, messages: [] });
        const saved = [
          { id: 'u1', sender: 'user', content: 'uno', timestamp: '10:00' },
          { id: 'a1', sender: 'assistant', content: 'risposta uno', timestamp: '10:00' },
          { id: 'u2', sender: 'user', content: 'due', timestamp: '10:01' },
        ];
        return jsonResponse({ thread_id: THREAD, messages: saved, is_active: reads >= 3, queued: [] });
      },
      'POST /v1/invoke_stream': () =>
        sseResponse([{ type: 'final', response: { thread_id: THREAD, mode: 'chat', response: 'risposta uno', queued_next: true } }, '[DONE]']),
      [`GET /v1/threads/${THREAD}/stream`]: () =>
        sseResponse([
          { type: 'content', delta: 'risposta due' },
          { type: 'final', response: { thread_id: THREAD, mode: 'chat', response: 'risposta due' } },
          '[DONE]',
        ]),
    });
    const { result } = await renderBusy();

    await act(() => result.current.handleSendMessage('uno', { execute: true }));

    await waitFor(() => expect(result.current.currentMessages.map((m) => m.content)).toContain('risposta due'));
    expect(reads).toBe(3);
    expect(requests.some((r) => r.method === 'GET' && r.path === `/v1/threads/${THREAD}/stream`)).toBe(true);
    expect(result.current.currentMessages.map((m) => `${m.sender}: ${m.content}`)).toEqual([
      'user: uno',
      'assistant: risposta uno',
      'user: due',
      'assistant: risposta due',
    ]);
    expect(result.current.queuedMessages).toEqual([]);
    await waitFor(() => expect(result.current.isLoadingChat).toBe(false));
  });

  it('rigenera e modifica restano bloccati finché la coda non è vuota', async () => {
    const { requests } = mockBackend({
      [`GET /v1/threads/${THREAD}`]: () =>
        jsonResponse({
          thread_id: THREAD,
          messages: [
            { id: 'u1', sender: 'user', content: 'uno', timestamp: '10:00' },
            { id: 'a1', sender: 'assistant', content: 'risposta', timestamp: '10:00' },
          ],
          queued: [queuedItem('qa', 'due')],
        }),
      'POST /v1/invoke_stream': () => sseResponse(['[DONE]']),
    });
    const { result } = await renderBusy();
    await waitFor(() => expect(result.current.queuedMessages).toHaveLength(1));

    await act(() => result.current.handleRegenerateMessage('a1'));
    await act(() => result.current.handleEditPrompt('u1', { content: 'uno bis' }));

    expect(requests.filter((r) => r.path === '/v1/invoke_stream')).toHaveLength(0);
  });

  it('se il primo evento non è `queued` (il turno era appena finito) smette di leggere invece di consumare il turno', async () => {
    let posts = 0;
    let secondSignal: AbortSignal | undefined;
    let finishFirst: (r: Response) => void = () => {};
    const { requests } = mockBackend({
      [`GET /v1/threads/${THREAD}`]: () => jsonResponse({ thread_id: THREAD, messages: [] }),
      'POST /v1/invoke_stream': (_req, init) => {
        posts += 1;
        if (posts === 1) return new Promise<Response>((resolve) => (finishFirst = resolve));
        secondSignal = init?.signal ?? undefined;
        // Turno partito subito: un delta, poi lo stream resta aperto finché la richiesta non viene annullata
        const encoder = new TextEncoder();
        return new Response(
          new ReadableStream({
            start(controller) {
              controller.enqueue(encoder.encode('data: {"type":"content","delta":"parto"}\n\n'));
              init?.signal?.addEventListener('abort', () => controller.error(new DOMException('aborted', 'AbortError')));
            },
          }),
          { headers: { 'Content-Type': 'text/event-stream' } }
        );
      },
    });
    const { result } = await renderBusy();
    let first: Promise<void> = Promise.resolve();
    act(() => {
      first = result.current.handleSendMessage('uno', { execute: true });
    });
    await waitFor(() => expect(result.current.isLoadingChat).toBe(true));

    await act(() => result.current.handleSendMessage('due', { execute: true }));

    expect(secondSignal?.aborted).toBe(true);
    expect(result.current.queuedMessages).toEqual([]);
    expect(requests.filter((r) => r.path === '/v1/invoke_stream')).toHaveLength(2);
    await act(async () => {
      finishFirst(sseResponse(['[DONE]']));
      await first;
    });
  });

  it('due conversazioni lavorano insieme, ognuna con la sua risposta, il suo stato e il suo stop', async () => {
    const streams: Record<string, ReturnType<typeof openSseResponse>> = {};
    const { requests } = mockBackend({
      'GET /v1/threads/tA': () => jsonResponse({ thread_id: 'tA', messages: [] }),
      'GET /v1/threads/tB': () => jsonResponse({ thread_id: 'tB', messages: [] }),
      'POST /v1/invoke_stream': (req, init) => {
        const id = req.body.thread_id;
        return (streams[id] = openSseResponse([{ type: 'content', delta: `parte ${id}` }], init?.signal));
      },
      'POST /v1/chat/stop': () => jsonResponse({ stopped: true }),
    });
    const { result, rerender } = renderHook(({ id }) => useChat(id), { initialProps: { id: 'tA' } });
    await waitFor(() => expect(result.current.isLoadingChat).toBe(false));
    act(() => void result.current.handleSendMessage('uno', { execute: true }));
    await waitFor(() => expect(result.current.currentMessages.at(-1)?.content).toBe('parte tA'));
    act(() => streams.tA.push([{ type: 'status', status: 'paused' }]));
    await waitFor(() => expect(result.current.isPaused).toBe(true));

    // Nell'altra non c'è traccia del turno in corso, e si può scrivere
    rerender({ id: 'tB' });
    await waitFor(() => expect(result.current.isLoadingChat).toBe(false));
    expect(result.current.isPaused).toBe(false);
    act(() => void result.current.handleSendMessage('due', { execute: true }));
    await waitFor(() => expect(result.current.currentMessages.map((m) => m.content)).toEqual(['due', 'parte tB']));
    expect(requests.filter((r) => r.path === '/v1/invoke_stream').map((r) => [r.body.thread_id, r.body.input])).toEqual([['tA', 'uno'], ['tB', 'due']]);
    expect(result.current.queuedMessages).toEqual([]);

    // Finisce quella che non si vede: questa continua, e «Interrompi» ferma solo questa
    await act(async () => streams.tA.push([{ type: 'final', response: { thread_id: 'tA', mode: 'act', response: 'fine A', tool_used: 'x' } }, '[DONE]']));
    expect(result.current.isLoadingChat).toBe(true);
    expect(result.current.diagnostics.activeTool).toBeUndefined();
    await act(() => result.current.handleStop());
    expect(requests.filter((r) => r.path === '/v1/chat/stop').map((r) => r.body.thread_id)).toEqual(['tB']);
    expect(result.current.isLoadingChat).toBe(false);

    rerender({ id: 'tA' });
    await waitFor(() => expect(result.current.isLoadingChat).toBe(false));
    expect(result.current.isPaused).toBe(false);
  });

  it('«Interrompi» ferma la conversazione aperta e lascia lavorare quella partita prima', async () => {
    const { requests } = mockBackend({
      'GET /v1/threads/tA': () => jsonResponse({ thread_id: 'tA', messages: [] }),
      'GET /v1/threads/tB': () => jsonResponse({ thread_id: 'tB', messages: [] }),
      'POST /v1/invoke_stream': (_req, init) => openSseResponse([{ type: 'content', delta: 'x' }], init?.signal),
      'POST /v1/chat/stop': () => jsonResponse({ stopped: true }),
    });
    const { result, rerender } = renderHook(({ id }) => useChat(id), { initialProps: { id: 'tA' } });
    for (const id of ['tA', 'tB']) {
      rerender({ id });
      await waitFor(() => expect(result.current.isLoadingChat).toBe(false));
      act(() => void result.current.handleSendMessage(id, { execute: true }));
      await waitFor(() => expect(result.current.currentMessages.at(-1)?.content).toBe('x'));
    }

    await act(() => result.current.handleStop());

    expect(requests.filter((r) => r.path === '/v1/chat/stop').map((r) => r.body.thread_id)).toEqual(['tB']);
    expect(result.current.isLoadingChat).toBe(false);
    rerender({ id: 'tA' });
    expect(result.current.isLoadingChat).toBe(true);
  });

  it("l'errore di una conversazione si vede lì e non in un'altra", async () => {
    let fail: (r: Response) => void = () => {};
    const { requests } = mockBackend({
      'GET /v1/threads/tA': () => jsonResponse({ thread_id: 'tA', messages: [] }),
      'GET /v1/threads/tB': () => jsonResponse({ thread_id: 'tB', messages: [] }),
      'POST /v1/invoke_stream': () => new Promise<Response>((resolve) => (fail = resolve)),
    });
    const { result, rerender } = renderHook(({ id }) => useChat(id), { initialProps: { id: 'tA' } });
    await waitFor(() => expect(result.current.isLoadingChat).toBe(false));
    let sending: Promise<void> = Promise.resolve();
    act(() => {
      sending = result.current.handleSendMessage('uno', { execute: true });
    });
    await waitFor(() => expect(requests.some((r) => r.path === '/v1/invoke_stream')).toBe(true));
    rerender({ id: 'tB' });
    await act(async () => {
      fail(jsonResponse({ detail: 'guasto' }, 500));
      await sending;
    });
    expect(result.current.chatError).toBeNull();
    rerender({ id: 'tA' });
    expect(result.current.chatError).toContain('guasto');
    act(() => result.current.clearChatError());
    expect(result.current.chatError).toBeNull();
  });
});
