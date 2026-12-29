import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { FormattedMessage } from '../api/chat';
import { jsonResponse, mockBackend, openSseResponse, sseResponse, type RecordedRequest } from '../test/backend';
import { useChat } from './useChat';
import { useChatOptions } from './useChatOptions';

const THREAD = 't1';

const finalEvent = (text: string, extra: object = {}) => ({
  type: 'final',
  response: { thread_id: THREAD, mode: 'act', response: text, tool_used: 'list_containers', ...extra },
});

/** Backend con un thread esistente e uno stream che risponde "Risposta N" alla N-esima richiesta. */
function setupBackend(thread: object = { thread_id: THREAD, messages: [] }) {
  let turn = 0;
  return mockBackend(
    {
      [`GET /v1/threads/${THREAD}`]: () => jsonResponse(thread),
      'POST /v1/invoke_stream': () => {
        turn += 1;
        return sseResponse([
          { type: 'reasoning', delta: `ragiono ${turn}` },
          { type: 'content', delta: 'Rispo' },
          { type: 'content', delta: `sta ${turn}` },
          finalEvent(`Risposta ${turn}`),
          '[DONE]',
        ]);
      },
      'POST /v1/chat/stop': () => jsonResponse({ status: 'stopped' }),
    },
    [[/\/messages\/[^/]+\/(version|versions_data)$/, () => jsonResponse({ status: 'ok' })]]
  );
}

async function renderChat() {
  const hook = renderHook(() => useChat(THREAD));
  await waitFor(() => expect(hook.result.current.isLoadingChat).toBe(false));
  return hook;
}

const streamRequests = (requests: RecordedRequest[]) => requests.filter((r) => r.path === '/v1/invoke_stream');
const contents = (messages: FormattedMessage[]) => messages.map((m) => `${m.sender}: ${m.content}`);

beforeEach(() => {
  vi.spyOn(console, 'error').mockImplementation(() => {});
  vi.spyOn(console, 'warn').mockImplementation(() => {});
});

describe('useChat — invio', () => {
  it('aggiunge prompt e risposta, mantiene il reasoning in streaming e aggiorna la diagnostica', async () => {
    const { requests } = setupBackend();
    const { result } = await renderChat();

    await act(() =>
      result.current.handleSendMessage('elenca i container', {
        mode: 'act',
        execute: true,
        model: 'LFM2.5',
        webSearch: 'off',
        securityMode: 'normal',
        delegation: 'always',
        images: [],
      })
    );

    const messages = result.current.currentMessages;
    expect(contents(messages)).toEqual(['user: elenca i container', 'assistant: Risposta 1']);
    expect(messages[1].reasoning_content).toBe('ragiono 1');
    expect(messages[1].tool_used).toBe('list_containers');
    expect(result.current.diagnostics.activeTool).toBe('list_containers');
    expect(result.current.isLoadingChat).toBe(false);
    expect(streamRequests(requests)[0].body).toEqual({
      input: 'elenca i container',
      thread_id: THREAD,
      force_mode: 'act',
      execute: true,
      model: 'LFM2.5',
      web_search: 'off',
      security_mode: 'normal',
      delegation: 'always',
    });
  });

  it('crea un thread nuovo e lo notifica se non ce n\'è uno selezionato', async () => {
    setupBackend();
    const onThreadCreated = vi.fn();
    const { result } = renderHook(() => useChat(null, onThreadCreated));
    await act(() => result.current.handleSendMessage('ciao', { execute: true }));
    expect(onThreadCreated).toHaveBeenCalledWith(expect.stringMatching(/^thread_\d+_[0-9a-f]+$/), 'ciao', undefined);
  });

  it('su evento `error` sostituisce il placeholder con un messaggio di errore', async () => {
    mockBackend({
      [`GET /v1/threads/${THREAD}`]: () => jsonResponse({ thread_id: THREAD, messages: [] }),
      'POST /v1/invoke_stream': () => sseResponse([{ type: 'content', delta: 'parz' }, { type: 'error', error: 'LLM non disponibile' }]),
    });
    const { result } = await renderChat();

    await act(() => result.current.handleSendMessage('ciao', { execute: true }));

    const [, reply] = result.current.currentMessages;
    expect(result.current.currentMessages).toHaveLength(2);
    expect(reply).toMatchObject({ isError: true, content: 'Errore: LLM non disponibile' });
    expect(result.current.chatError).toBe("Errore dell'API: LLM non disponibile");
    expect(result.current.isLoadingChat).toBe(false);
  });

  it('mostra il dettaglio di un 422 in forma leggibile', async () => {
    mockBackend({
      [`GET /v1/threads/${THREAD}`]: () => jsonResponse({ thread_id: THREAD, messages: [] }),
      'POST /v1/invoke_stream': () => jsonResponse({ detail: [{ loc: ['body', 'input'], msg: 'campo obbligatorio' }] }, 422),
    });
    const { result } = await renderChat();
    await act(() => result.current.handleSendMessage('', { execute: true }));
    expect(result.current.chatError).toBe("Errore dell'API: input: campo obbligatorio");
  });
});

describe('useChat — versioni', () => {
  it('la rigenerazione aggiunge una versione e la salva sul backend', async () => {
    const { requests } = setupBackend();
    const { result } = await renderChat();
    await act(() => result.current.handleSendMessage('domanda', { execute: true }));
    const assistantId = result.current.currentMessages[1].id;

    await act(() => result.current.handleRegenerateMessage(assistantId));

    const reply = result.current.currentMessages[1];
    expect(reply.content).toBe('Risposta 2');
    expect(reply.versionIndex).toBe(1);
    expect(reply.versions?.map((v) => v.content)).toEqual(['Risposta 1', 'Risposta 2']);
    expect(streamRequests(requests)[1].body.input).toBe('domanda');
    const saved = requests.find((r) => r.path.endsWith(`/messages/${assistantId}/versions_data`));
    expect(saved?.body.version_index).toBe(1);
    expect(saved?.body.versions).toHaveLength(2);
  });

  it('rifatta con il provider scelto, solo quella richiesta porta il consenso', async () => {
    const { requests } = setupBackend();
    const { result } = await renderChat();
    await act(() => result.current.handleSendMessage('domanda', { execute: true, provider: 'llamacpp', model: 'locale' }));
    const assistantId = result.current.currentMessages[1].id;

    await act(() => result.current.handleRegenerateMessage(assistantId, undefined, { provider: 'openrouter', model: 'nuvola', grant: ['label'] }));
    expect(streamRequests(requests)[1].body).toMatchObject({ input: 'domanda', provider: 'openrouter', model: 'nuvola', provider_grant: ['label'] });

    // Una rigenerazione normale non lo eredita: il consenso valeva per quella risposta
    await act(() => result.current.handleRegenerateMessage(assistantId));
    expect(streamRequests(requests)[2].body.provider_grant).toBeUndefined();
  });

  it('in incognito rigenerare o modificare resta in incognito, e nulla si salva', async () => {
    const { requests } = setupBackend();
    const { result } = await renderChat();
    await act(() => result.current.handleSendMessage('domanda', { execute: true, incognito: true, webSearch: 'off' }));
    const [user, answer] = result.current.currentMessages;
    await act(() => result.current.handleRegenerateMessage(answer.id));
    await act(() => result.current.handleRegenerateMessage(answer.id, undefined, { provider: 'openrouter', grant: ['label'] }));
    await act(() => result.current.handleEditPrompt(user.id, { content: 'altra domanda', mode: 'chat' }));
    const sent = streamRequests(requests);
    expect(sent).toHaveLength(4);
    for (const r of sent) expect(r.body).toMatchObject({ incognito: true, web_search: 'off' });
    expect(requests.some((r) => r.path.includes('versions'))).toBe(false);
  });

  it('la modifica del prompt rigenera la risposta con il testo nuovo', async () => {
    const { requests } = setupBackend();
    const { result } = await renderChat();
    await act(() => result.current.handleSendMessage('prompt originale', { execute: true }));
    const userId = result.current.currentMessages[0].id;

    await act(() => result.current.handleEditPrompt(userId, { content: 'prompt corretto', mode: 'ask' }));

    expect(streamRequests(requests).map((r) => r.body.input)).toEqual(['prompt originale', 'prompt corretto']);
    expect(streamRequests(requests)[1].body.force_mode).toBe('ask');
    const [prompt, reply] = result.current.currentMessages;
    expect(prompt.versions?.map((v) => v.content)).toEqual(['prompt originale', 'prompt corretto']);
    expect(reply.content).toBe('Risposta 2');
  });

  it('il cambio di versione mostra la versione scelta e lo comunica al backend', async () => {
    const { requests } = setupBackend();
    const { result } = await renderChat();
    await act(() => result.current.handleSendMessage('domanda', { execute: true }));
    const assistantId = result.current.currentMessages[1].id;
    await act(() => result.current.handleRegenerateMessage(assistantId));

    act(() => result.current.handleSwitchVersion(assistantId, 0));

    expect(result.current.currentMessages[1]).toMatchObject({ content: 'Risposta 1', versionIndex: 0 });
    await waitFor(() =>
      expect(requests.find((r) => r.path.endsWith(`/messages/${assistantId}/version`))?.body).toEqual({ version_index: 0 })
    );
  });
});

describe('useChat — turni in corso', () => {
  it('all\'apertura di un thread attivo si riaggancia allo stream', async () => {
    mockBackend({
      [`GET /v1/threads/${THREAD}`]: () =>
        jsonResponse({
          thread_id: THREAD,
          is_active: true,
          messages: [
            { id: 'u1', sender: 'user', content: 'domanda', timestamp: '10:00' },
            { id: 'a1', sender: 'assistant', content: '', timestamp: '10:00' },
          ],
        }),
      [`GET /v1/threads/${THREAD}/stream`]: (_req, init) =>
        openSseResponse([{ type: 'sync', content: 'Già scritto', reasoning_content: 'pensiero' }, { type: 'content', delta: ', poi il resto.' }], init?.signal),
    });
    const { result } = renderHook(() => useChat(THREAD));

    await waitFor(() => expect(result.current.currentMessages[1]?.content).toBe('Già scritto, poi il resto.'));
    expect(result.current.currentMessages[1]).toMatchObject({
      id: 'a1',
      content: 'Già scritto, poi il resto.',
      reasoning_content: 'pensiero',
    });
  });

  it('un ripiego al modello locale durante il turno finisce nel messaggio, una volta per (da, a, motivo)', async () => {
    const note = { type: 'provider_fallback', from: 'cloud', to: 'local', reason: 'budget' };
    mockBackend({
      [`GET /v1/threads/${THREAD}`]: () =>
        jsonResponse({
          thread_id: THREAD,
          is_active: true,
          messages: [
            { id: 'u1', sender: 'user', content: 'domanda', timestamp: '10:00' },
            { id: 'a1', sender: 'assistant', content: '', timestamp: '10:00' },
          ],
        }),
      [`GET /v1/threads/${THREAD}/stream`]: (_req, init) =>
        openSseResponse([note, { ...note }, { ...note, from: 'cloud2', reason: 'label' }, { type: 'content', delta: 'ok' }], init?.signal),
    });
    const { result } = renderHook(() => useChat(THREAD));

    await waitFor(() => expect(result.current.currentMessages[1]?.content).toBe('ok'));
    expect(result.current.currentMessages[1].fallbacks).toEqual([
      { from: 'cloud', to: 'local', reason: 'budget' },
      { from: 'cloud2', to: 'local', reason: 'label' },
    ]);
  });

  it('la risposta finale porta i ripieghi del turno nel messaggio', async () => {
    mockBackend({
      [`GET /v1/threads/${THREAD}`]: () => jsonResponse({ thread_id: THREAD, messages: [] }),
      'POST /v1/invoke_stream': () =>
        sseResponse([
          { type: 'provider_fallback', from: 'cloud', to: 'local', reason: 'label' },
          finalEvent('Risposta', { fallbacks: [{ from: 'cloud', to: 'local', reason: 'label' }] }),
          '[DONE]',
        ]),
    });
    const { result } = await renderChat();

    await act(() => result.current.handleSendMessage('ciao', { mode: 'chat', execute: false }));
    const last = result.current.currentMessages.at(-1);
    expect(last?.content).toBe('Risposta');
    expect(last?.fallbacks).toEqual([{ from: 'cloud', to: 'local', reason: 'label' }]);
  });

  it('dallo storico un messaggio con ripieghi li conserva', async () => {
    const fallbacks = [{ from: 'cloud', to: 'local', reason: 'budget' }];
    mockBackend({
      [`GET /v1/threads/${THREAD}`]: () =>
        jsonResponse({
          thread_id: THREAD,
          messages: [
            { id: 'u1', sender: 'user', content: 'domanda', timestamp: '10:00' },
            { id: 'a1', sender: 'assistant', content: 'risposta', timestamp: '10:00', fallbacks },
          ],
        }),
    });
    const { result } = await renderChat();
    await waitFor(() => expect(result.current.currentMessages).toHaveLength(2));
    expect(result.current.currentMessages[1].fallbacks).toEqual(fallbacks);
  });

  it('dallo storico tiene i task della conversazione, per raggruppare i loro messaggi', async () => {
    const tasks = [{ task_id: 'tsk_a', thread_id: THREAD, request: 'x', mode: 'act', status: 'completed', created_at: '2026-12-14T10:00:00Z', steps_done: 2 }];
    mockBackend({
      [`GET /v1/threads/${THREAD}`]: () =>
        jsonResponse({ thread_id: THREAD, tasks, messages: [{ id: 'a1', sender: 'assistant', content: 'fatto', timestamp: '10:00', task_id: 'tsk_a' }] }),
    });
    const { result } = await renderChat();
    await waitFor(() => expect(result.current.currentMessages).toHaveLength(1));
    expect(result.current.currentTasks).toEqual(tasks);
  });

  it('lo stop annulla la richiesta e lo segnala al backend', async () => {
    const { requests } = mockBackend({
      [`GET /v1/threads/${THREAD}`]: () => jsonResponse({ thread_id: THREAD, messages: [] }),
      'POST /v1/chat/stop': () => jsonResponse({ status: 'stopped' }),
      // Stream che resta aperto finché la richiesta non viene annullata
      'POST /v1/invoke_stream': (_req, init) =>
        new Promise<Response>((_resolve, reject) =>
          init?.signal?.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')))
        ),
    });
    const { result } = await renderChat();

    let sending: Promise<void> = Promise.resolve();
    act(() => {
      sending = result.current.handleSendMessage('lungo', { execute: true });
    });
    await waitFor(() => expect(result.current.isLoadingChat).toBe(true));

    await act(() => result.current.handleStop());
    await act(() => sending);

    expect(requests.some((r) => r.path === '/v1/chat/stop' && r.body.thread_id === THREAD)).toBe(true);
    expect(result.current.isLoadingChat).toBe(false);
    expect(result.current.chatError).toBeNull();
  });

  it('aprendo un altro thread durante uno stream ne carica lo storico una volta; tornando, lo stream non si ricarica', async () => {
    const { requests } = mockBackend({
      [`GET /v1/threads/${THREAD}`]: () => jsonResponse({ thread_id: THREAD, messages: [] }),
      'GET /v1/threads/t2': () =>
        jsonResponse({ thread_id: 't2', title: 'Altro', messages: [{ id: 'u9', sender: 'user', content: 'storico di t2', timestamp: '09:00' }] }),
      'POST /v1/chat/stop': () => jsonResponse({ status: 'stopped' }),
      'POST /v1/invoke_stream': (_req, init) =>
        new Promise<Response>((_resolve, reject) =>
          init?.signal?.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')))
        ),
    });
    const { result, rerender } = renderHook(({ id }) => useChat(id), { initialProps: { id: THREAD } });
    await waitFor(() => expect(result.current.isLoadingChat).toBe(false));
    let sending: Promise<void> = Promise.resolve();
    act(() => {
      sending = result.current.handleSendMessage('lungo', { execute: true });
    });

    rerender({ id: 't2' });
    await waitFor(() => expect(contents(result.current.currentMessages)).toEqual(['user: storico di t2']));
    expect(result.current.currentThreadTitle).toBe('Altro');
    expect(requests.filter((r) => r.path === '/v1/threads/t2')).toHaveLength(1);

    rerender({ id: THREAD });
    expect(contents(result.current.currentMessages)).toEqual(['user: lungo', 'assistant: ']);
    expect(requests.filter((r) => r.path === `/v1/threads/${THREAD}`)).toHaveLength(1);

    await act(() => result.current.handleStop());
    await act(() => sending);
  });
});

describe('useChat — ripresa dopo un\'approvazione', () => {
  const approval = { id: 'a1', sender: 'assistant', content: 'Confermi?', timestamp: '10:00', approval_required: true, request_id: 'apr_1' };

  it('il seguito arriva in streaming in un messaggio nuovo e la richiesta resta risolta', async () => {
    const { requests } = mockBackend({
      [`GET /v1/threads/${THREAD}`]: () => jsonResponse({ thread_id: THREAD, messages: [approval] }),
      [`GET /v1/threads/${THREAD}/stream`]: () =>
        sseResponse([{ type: 'content', delta: 'Fatt' }, finalEvent('Fatto: tutti i passi eseguiti.'), '[DONE]']),
    });
    const { result } = await renderChat();

    await act(() => result.current.handleApprovalResolved('apr_1', 'approve', { request_id: 'apr_1', status: 'approved', resumed: true, thread_id: THREAD }));

    expect(contents(result.current.currentMessages)).toEqual(['assistant: Confermi?', 'assistant: Fatto: tutti i passi eseguiti.']);
    expect(result.current.currentMessages[0].id).toBe('a1');
    expect(requests.some((r) => r.path === `/v1/threads/${THREAD}/stream`)).toBe(true);
    expect(result.current.isLoadingChat).toBe(false);
  });

  it('dallo storico, una richiesta seguita da altri messaggi non chiede più conferma', async () => {
    mockBackend({
      [`GET /v1/threads/${THREAD}`]: () =>
        jsonResponse({ thread_id: THREAD, messages: [approval, { id: 'a2', sender: 'assistant', content: 'Fatto.', timestamp: '10:01' }] }),
    });
    const { result } = await renderChat();
    expect(result.current.currentMessages[0].approval_resolved).toBe(true);
    expect(result.current.currentMessages[1].approval_resolved).toBeUndefined();
  });

  it('riaprendo il thread durante la ripresa non sovrascrive il messaggio con la richiesta', async () => {
    mockBackend({
      [`GET /v1/threads/${THREAD}`]: () => jsonResponse({ thread_id: THREAD, messages: [approval], is_active: true }),
      [`GET /v1/threads/${THREAD}/stream`]: () => sseResponse([finalEvent('Fatto.'), '[DONE]']),
    });
    const { result } = renderHook(() => useChat(THREAD));
    await waitFor(() => expect(contents(result.current.currentMessages)).toEqual(['assistant: Confermi?', 'assistant: Fatto.']));
  });
});

describe('useChat — modello come coppia (provider, modello)', () => {
  const DEFAULT = { provider: 'llamacpp', model: 'Qwen3.6-35B' };

  /** Chat e opzioni come le collega il componente: il modello salvato nel thread arriva alle opzioni. */
  async function renderChatWithOptions() {
    const hook = renderHook(() => {
      const chat = useChat(THREAD);
      const options = useChatOptions(THREAD, DEFAULT, chat.threadModel);
      return { chat, options };
    });
    await waitFor(() => expect(hook.result.current.chat.isLoadingChat).toBe(false));
    return hook;
  }

  it('la richiesta porta il provider accanto al modello', async () => {
    const { requests } = setupBackend();
    const { result } = await renderChat();
    await act(() => result.current.handleSendMessage('ciao', { execute: true, provider: 'bedrock', model: 'claude' }));
    expect(streamRequests(requests)[0].body).toMatchObject({ provider: 'bedrock', model: 'claude' });
  });

  it('scegliendo "Alto" la richiesta porta reasoning_effort; con Auto il campo manca', async () => {
    const { requests } = setupBackend();
    const { result } = await renderChatWithOptions();
    await act(() => result.current.chat.handleSendMessage('uno', result.current.options.toSendOptions()));
    expect(streamRequests(requests)[0].body).not.toHaveProperty('reasoning_effort');

    act(() => result.current.options.setReasoningEffort('high'));
    await act(() => result.current.chat.handleSendMessage('due', result.current.options.toSendOptions()));
    expect(streamRequests(requests)[1].body).toMatchObject({ reasoning_effort: 'high' });
  });

  it('aprendo una conversazione ne ripristina provider e modello, e l\'invio li usa', async () => {
    const { requests } = setupBackend({ thread_id: THREAD, messages: [], provider: 'bedrock', model: 'claude' });
    const { result } = await renderChatWithOptions();
    await waitFor(() => expect(result.current.options.selection).toEqual({ provider: 'bedrock', model: 'claude' }));

    await act(() => result.current.chat.handleSendMessage('ciao', result.current.options.toSendOptions()));
    expect(streamRequests(requests)[0].body).toMatchObject({ provider: 'bedrock', model: 'claude' });
  });

  it('una conversazione senza modello salvato parte dal predefinito del catalogo', async () => {
    const { requests } = setupBackend({ thread_id: THREAD, messages: [] });
    const { result } = await renderChatWithOptions();
    expect(result.current.options.selection).toEqual(DEFAULT);

    await act(() => result.current.chat.handleSendMessage('ciao', result.current.options.toSendOptions()));
    expect(streamRequests(requests)[0].body).toMatchObject({ provider: 'llamacpp', model: 'Qwen3.6-35B' });
  });

  it('la modifica del prompt con un altro provider lo manda nella richiesta', async () => {
    const { requests } = setupBackend();
    const { result } = await renderChat();
    await act(() => result.current.handleSendMessage('prompt', { execute: true }));
    const userId = result.current.currentMessages[0].id;
    await act(() => result.current.handleEditPrompt(userId, { content: 'nuovo', provider: 'ollama', model: 'llama3' }));
    expect(streamRequests(requests)[1].body).toMatchObject({ input: 'nuovo', provider: 'ollama', model: 'llama3' });
  });
});
