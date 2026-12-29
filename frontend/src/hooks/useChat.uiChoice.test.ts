import { act, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { UiBlock } from '../api/ui';
import { jsonResponse, mockBackend, sseResponse } from '../test/backend';
import { useChat } from './useChat';

const THREAD = 't1';
const BLOCK: UiBlock = { id: 'ui_1', version: 1, surface: 'web', spoken: 'Scegli.', components: [{ type: 'choice', options: [{ id: 'si', label: 'Spegni' }] }] };
const final = (extra: object = {}) => ({ type: 'final', response: { thread_id: THREAD, mode: 'act', response: 'Fatto.', ...extra } });
const CHOSEN = { execute: true, uiChoice: { block_id: 'ui_1', option_id: 'si' } };

function backend(reply: () => Response | Promise<Response> = () => sseResponse([final(), '[DONE]']), messages: object[] = []) {
  return mockBackend(
    { [`GET /v1/threads/${THREAD}`]: () => jsonResponse({ thread_id: THREAD, messages }), 'POST /v1/invoke_stream': reply },
    [[/\/messages\//, () => jsonResponse({ status: 'ok' })]],
  );
}

async function renderChat() {
  const hook = renderHook(() => useChat(THREAD));
  await waitFor(() => expect(hook.result.current.isLoadingChat).toBe(false));
  return hook;
}

const posts = (requests: { path: string; body: any }[]) => requests.filter((r) => r.path === '/v1/invoke_stream');

beforeEach(() => {
  vi.spyOn(console, 'error').mockImplementation(() => {});
  vi.spyOn(console, 'warn').mockImplementation(() => {});
});
afterEach(() => vi.unstubAllGlobals());

describe('useChat — interfacce di show_ui', () => {
  it('di un pulsante manda solo gli id, mai il testo, e il messaggio è segnato', async () => {
    const { requests } = backend();
    const { result } = await renderChat();
    await act(() => result.current.handleSendMessage('Spegni', CHOSEN));

    expect(posts(requests)[0].body.ui_choice).toEqual({ block_id: 'ui_1', option_id: 'si' });
    expect(posts(requests)[0].body).not.toHaveProperty('input');
    expect(result.current.currentMessages[0]).toMatchObject({ content: 'Spegni', chosen: true, ui_choice: CHOSEN.uiChoice });
  });

  it('il blocco arriva in streaming e resta con la risposta', async () => {
    backend(() => sseResponse([{ type: 'ui_block', block: BLOCK }, final({ ui_blocks: [BLOCK] }), '[DONE]']));
    const { result } = await renderChat();
    await act(() => result.current.handleSendMessage('mostra', { execute: true }));
    expect(result.current.currentMessages[1].ui_blocks).toEqual([BLOCK]);
  });

  it('il blocco si vede prima della fine del turno', async () => {
    let finish: () => void = () => {};
    backend(
      () =>
        new Response(
          new ReadableStream({
            start(c) {
              c.enqueue(new TextEncoder().encode(`data: ${JSON.stringify({ type: 'ui_block', block: BLOCK })}\n\n`));
              finish = () => {
                c.enqueue(new TextEncoder().encode(`data: ${JSON.stringify(final({ ui_blocks: [BLOCK] }))}\n\ndata: [DONE]\n\n`));
                c.close();
              };
            },
          }),
          { headers: { 'Content-Type': 'text/event-stream' } },
        ),
    );
    const { result } = await renderChat();
    let turn: Promise<void> = Promise.resolve();
    act(() => {
      turn = result.current.handleSendMessage('mostra', { execute: true });
    });
    await waitFor(() => expect(result.current.currentMessages[1]?.ui_blocks).toEqual([BLOCK]));
    expect(result.current.currentMessages[1].content).toBe('');
    await act(async () => {
      finish();
      await turn;
    });
  });

  it('una scelta rifiutata non lascia messaggi, e dice perché', async () => {
    backend(() => jsonResponse({ detail: { code: 'choice_stale', message: 'La conversazione è andata avanti: la scelta non vale più.' } }, 409));
    const { result } = await renderChat();
    await act(() => result.current.handleSendMessage('Spegni', CHOSEN));
    expect(result.current.currentMessages).toEqual([]);
    expect(result.current.chatError).toBe("Errore dell'API: La conversazione è andata avanti: la scelta non vale più.");
  });

  it('una scelta non si accoda dietro un turno in corso', async () => {
    let release: (r: Response) => void = () => {};
    const { requests } = backend(() => new Promise<Response>((resolve) => (release = resolve)));
    const { result } = await renderChat();
    let first: Promise<void> = Promise.resolve();
    act(() => {
      first = result.current.handleSendMessage('uno', { execute: true });
    });
    await waitFor(() => expect(result.current.isLoadingChat).toBe(true));
    await act(() => result.current.handleSendMessage('Spegni', CHOSEN));
    expect(posts(requests)).toHaveLength(1);
    await act(async () => {
      release(sseResponse([final(), '[DONE]']));
      await first;
    });
  });

  it('la risposta a un pulsante non si rigenera e il suo testo non si modifica: tornerebbe come testo scritto', async () => {
    const { requests } = backend(undefined, [
      { id: 'u1', sender: 'user', content: 'Spegni', timestamp: '', chosen: true, ui_choice: CHOSEN.uiChoice },
      { id: 'a1', sender: 'assistant', content: 'Fatto.', timestamp: '' },
    ]);
    const { result } = await renderChat();
    await act(() => result.current.handleRegenerateMessage('a1'));
    await act(() => result.current.handleEditPrompt('u1', { content: 'Spegni' }));
    expect(posts(requests)).toHaveLength(0);
    expect(result.current.currentMessages.map((m) => m.content)).toEqual(['Spegni', 'Fatto.']);
  });
});
