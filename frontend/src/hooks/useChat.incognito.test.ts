// L'incognito lato pagina: il backend non ha uno storico da rileggere, e niente deve uscire dall'incognito per sbaglio
import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { jsonResponse, mockBackend, openSseResponse, sseResponse, type RecordedRequest } from '../test/backend';
import { STREAM_TIMING, useChat, type SendOptions } from './useChat';

const INCOGNITO: SendOptions = { execute: true, incognito: true };
const final = (response: string, extra: object = {}) => ({ type: 'final', response: { mode: 'chat', response, ...extra }, ...extra });
const streams = (requests: RecordedRequest[]) => requests.filter((r) => r.path === '/v1/invoke_stream');

function renderChat(onDiscarded = vi.fn()) {
  const hook = renderHook(({ id }: { id: string | null }) => useChat(id, undefined, undefined, onDiscarded), { initialProps: { id: null as string | null } });
  return { ...hook, onDiscarded };
}

/** La prima risposta di una conversazione in incognito; l'id è quello che il backend ha ricevuto. */
async function start(hook: ReturnType<typeof renderChat>, requests: RecordedRequest[], options = INCOGNITO) {
  await act(() => hook.result.current.handleSendMessage('prima', options));
  const id = streams(requests)[0].body.thread_id as string;
  hook.rerender({ id });
  return id;
}

const texts = (hook: ReturnType<typeof renderChat>) => hook.result.current.currentMessages.map((m) => `${m.sender}: ${m.content}`);

beforeEach(() => {
  vi.spyOn(console, 'warn').mockImplementation(() => {});
  vi.spyOn(console, 'error').mockImplementation(() => {});
});

describe('useChat in incognito', () => {
  it('resta in incognito qualunque cosa dica l\'invio, anche dal piano, e non salva versioni', async () => {
    const { requests } = mockBackend({ 'POST /v1/invoke_stream': () => sseResponse([final('ok'), '[DONE]']) });
    const hook = renderChat();
    const id = await start(hook, requests);
    await act(() => hook.result.current.handleSendMessage('esegui il piano', { execute: true, isolated: true, clean: true }));
    expect(streams(requests)[1].body).toMatchObject({ thread_id: id, incognito: true });
    expect(streams(requests)[1].body).not.toHaveProperty('isolated');
    expect(hook.result.current.isIncognitoThread).toBe(true);
    await act(() => hook.result.current.handleRegenerateMessage(hook.result.current.currentMessages[3].id));
    expect(streams(requests)[2].body.incognito).toBe(true);
    expect(requests.some((r) => /versions|\/version$/.test(r.path))).toBe(false);
    await act(async () => {
      hook.result.current.handleSwitchVersion(hook.result.current.currentMessages[3].id, 0);
      await new Promise((r) => setTimeout(r, 20));
    });
    expect(requests.some((r) => /versions|\/version$/.test(r.path))).toBe(false);
  });

  it('uno stream caduto si riaggancia senza rileggere lo storico vuoto del backend', async () => {
    const delays = STREAM_TIMING.reconnectDelaysMs;
    STREAM_TIMING.reconnectDelaysMs = [0];
    try {
      const { requests } = mockBackend(
        { 'POST /v1/invoke_stream': () => sseResponse([{ type: 'content', delta: 'metà' }]) },
        [
          [/\/stream$/, () => sseResponse([{ type: 'sync', content: 'intera' }, final('intera'), '[DONE]'])],
          [/^\/v1\/threads\/[^/]+$/, () => jsonResponse({ messages: [], is_active: true })],
        ],
      );
      const hook = renderChat();
      await start(hook, requests);
      expect(texts(hook)).toEqual(['user: prima', 'assistant: intera']);
      expect(hook.result.current.currentMessages[1].reconnecting).toBeFalsy();
    } finally {
      STREAM_TIMING.reconnectDelaysMs = delays;
    }
  });

  it('ricaricare la conversazione non ne cancella i messaggi', async () => {
    const { requests } = mockBackend(
      { 'POST /v1/invoke_stream': () => sseResponse([final('ok'), '[DONE]']) },
      [[/^\/v1\/threads\/[^/]+$/, () => jsonResponse({ messages: [] })]],
    );
    const hook = renderChat();
    const id = await start(hook, requests);
    await act(() => hook.result.current.loadThreadHistory(id));
    expect(texts(hook)).toEqual(['user: prima', 'assistant: ok']);
  });

  it('un messaggio in coda compare quando parte, con la sua risposta', async () => {
    let finish!: () => void;
    let posts = 0;
    let waiting = [{ queue_id: 'q1', task: 'seconda' }];
    const { requests } = mockBackend(
      {
        'POST /v1/invoke_stream': (_req, init) => {
          posts++;
          if (posts > 1) return sseResponse([{ type: 'queued', thread_id: 't', queue_id: 'q1', position: 1 }, '[DONE]']);
          const open = openSseResponse([], init?.signal);
          finish = () => {
            waiting = [];
            open.push([{ type: 'final', response: { mode: 'chat', response: 'uno' }, queued_next: true }, '[DONE]']);
            open.end();
          };
          return open;
        },
      },
      [
        [/\/stream$/, () => sseResponse([final('due'), '[DONE]'])],
        [/^\/v1\/threads\/[^/]+$/, () => jsonResponse({ messages: [], is_active: true, queued: waiting })],
      ],
    );
    const hook = renderChat();
    let first!: Promise<void>;
    act(() => {
      first = hook.result.current.handleSendMessage('prima', INCOGNITO);
    });
    await waitFor(() => expect(streams(requests)).toHaveLength(1));
    hook.rerender({ id: streams(requests)[0].body.thread_id });
    await act(() => hook.result.current.handleSendMessage('seconda', INCOGNITO));
    expect(hook.result.current.queuedMessages.map((q) => q.task)).toEqual(['seconda']);
    await act(async () => {
      finish();
      await first;
    });
    await waitFor(() => expect(texts(hook)).toEqual(['user: prima', 'assistant: uno', 'user: seconda', 'assistant: due']));
    expect(hook.result.current.queuedMessages).toEqual([]);
  });

  it('un messaggio mandato a turno appena finito sul backend non si perde', async () => {
    let posts = 0;
    let finish!: () => void;
    const { requests } = mockBackend(
      {
        'POST /v1/invoke_stream': (_req, init) => {
          posts++;
          // Il secondo invio parte subito (nessun `queued`): la pagina smette di leggerlo e si riaggancia dopo il primo
          if (posts > 1) return openSseResponse([{ type: 'content', delta: 'd' }], init?.signal);
          const open = openSseResponse([], init?.signal);
          finish = () => {
            open.push([final('uno'), '[DONE]']);
            open.end();
          };
          return open;
        },
      },
      [
        [/\/stream$/, () => sseResponse([final('due'), '[DONE]'])],
        [/^\/v1\/threads\/[^/]+$/, () => jsonResponse({ messages: [], is_active: true })],
      ],
    );
    const hook = renderChat();
    let first!: Promise<void>;
    act(() => {
      first = hook.result.current.handleSendMessage('prima', INCOGNITO);
    });
    await waitFor(() => expect(streams(requests)).toHaveLength(1));
    hook.rerender({ id: streams(requests)[0].body.thread_id });
    await act(() => hook.result.current.handleSendMessage('seconda', INCOGNITO));
    await act(async () => {
      finish();
      await first;
    });
    await waitFor(() => expect(texts(hook)).toEqual(['user: prima', 'assistant: uno', 'user: seconda', 'assistant: due']));
  });

  it('lasciandola a metà turno: coda tolta, turno fermato, poi la memoria cancellata', async () => {
    let posts = 0;
    const { requests } = mockBackend(
      {
        'POST /v1/invoke_stream': (_req, init) =>
          ++posts > 1 ? sseResponse([{ type: 'queued', thread_id: 't', queue_id: 'q1', position: 1 }, '[DONE]']) : openSseResponse([], init?.signal),
        'POST /v1/chat/stop': () => jsonResponse({ status: 'stopped' }),
      },
      [
        [/\/queue\/q1$/, () => new Response(null, { status: 204 })],
        [/^\/v1\/incognito\/[^/]+$/, () => new Response(null, { status: 204 })],
      ],
    );
    const hook = renderChat();
    act(() => {
      void hook.result.current.handleSendMessage('prima', INCOGNITO);
    });
    await waitFor(() => expect(streams(requests)).toHaveLength(1));
    const id = streams(requests)[0].body.thread_id as string;
    hook.rerender({ id });
    await act(() => hook.result.current.handleSendMessage('seconda', INCOGNITO));
    hook.rerender({ id: null });
    await waitFor(() => expect(requests.some((r) => r.path === `/v1/incognito/${id}`)).toBe(true));
    expect(requests.slice(-3).map((r) => `${r.method} ${r.path}`)).toEqual([
      `DELETE /v1/threads/${id}/queue/q1`,
      'POST /v1/chat/stop',
      `DELETE /v1/incognito/${id}`,
    ]);
    expect(hook.onDiscarded).toHaveBeenCalledWith(id);
    expect(hook.result.current.isLoadingChat).toBe(false);
    hook.rerender({ id });
    expect(hook.result.current.currentMessages).toEqual([]);
  });
});

describe('useChat in incognito: cosa il backend deve tenere', () => {
  const ok = () => mockBackend({ 'POST /v1/invoke_stream': () => sseResponse([final('ok'), '[DONE]']) });

  it('rigenerare e modificare dicono quanti messaggi vengono prima, e quelli dopo spariscono', async () => {
    const { requests } = ok();
    const hook = renderChat();
    await start(hook, requests);
    await act(() => hook.result.current.handleSendMessage('seconda', INCOGNITO));
    await act(() => hook.result.current.handleSendMessage('terza', INCOGNITO));
    // Anche un messaggio nuovo lo porta: il backend capisce se ha perso la conversazione
    expect(streams(requests).map((r) => r.body.incognito_keep)).toEqual([0, 2, 4]);

    await act(() => hook.result.current.handleRegenerateMessage(hook.result.current.currentMessages[3].id));
    expect(streams(requests)[3].body).toMatchObject({ input: 'seconda', incognito: true, incognito_keep: 2 });
    expect(hook.result.current.currentMessages).toHaveLength(4);

    await act(() => hook.result.current.handleEditPrompt(hook.result.current.currentMessages[0].id, { content: 'corretta' }));
    expect(streams(requests)[4].body).toMatchObject({ input: 'corretta', incognito: true, incognito_keep: 0 });
    expect(texts(hook)).toEqual(['user: corretta', 'assistant: ok']);
  });

  it('gli avvisi di errore non si contano', async () => {
    let posts = 0;
    const { requests } = mockBackend({
      'POST /v1/invoke_stream': () => (++posts === 2 ? jsonResponse({ detail: 'rotto' }, 500) : sseResponse([final('ok'), '[DONE]'])),
    });
    const hook = renderChat();
    await start(hook, requests);
    await act(() => hook.result.current.handleSendMessage('fallisce', INCOGNITO));
    await act(() => hook.result.current.handleSendMessage('terza', INCOGNITO));
    await act(() => hook.result.current.handleRegenerateMessage(hook.result.current.currentMessages[5].id));
    // Prima di «terza»: prima e ok. «fallisce» non è arrivato e l'avviso di errore il backend non l'ha
    expect(streams(requests)[3].body.incognito_keep).toBe(2);
  });

  it('gli invii dello stesso millisecondo non si confondono', async () => {
    vi.spyOn(Date, 'now').mockReturnValue(1_700_000_000_000);
    let posts = 0;
    const { requests } = mockBackend({
      'POST /v1/invoke_stream': () => (++posts === 2 ? jsonResponse({ detail: 'rotto' }, 500) : sseResponse([final(`risposta ${posts}`), '[DONE]'])),
    });
    const hook = renderChat();
    await start(hook, requests);
    await act(() => hook.result.current.handleSendMessage('fallisce', INCOGNITO));
    await act(() => hook.result.current.handleSendMessage('terza', INCOGNITO));
    const messages = hook.result.current.currentMessages;
    expect(new Set(messages.map((m) => m.id)).size).toBe(messages.length);
    expect(texts(hook)).toEqual(['user: prima', 'assistant: risposta 1', 'user: fallisce', 'assistant: Errore: rotto', 'user: terza', 'assistant: risposta 3']);
  });

  it('una conversazione salvata non manda incognito_keep e non toglie messaggi', async () => {
    const { requests } = ok();
    const hook = renderChat();
    await start(hook, requests, { execute: true });
    await act(() => hook.result.current.handleSendMessage('seconda', { execute: true }));
    await act(() => hook.result.current.handleRegenerateMessage(hook.result.current.currentMessages[1].id));
    expect(streams(requests)[2].body).not.toHaveProperty('incognito_keep');
    expect(hook.result.current.currentMessages).toHaveLength(4);
  });
});
