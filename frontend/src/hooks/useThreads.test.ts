import { act, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { jsonResponse, mockBackend } from '../test/backend';
import { useThreads } from './useThreads';

const stored = { thread_id: 'thr-1', title: 'Backup del NAS', last_message: 'Fatto', checkpoint_count: 2 };

beforeEach(() => {
  vi.spyOn(console, 'error').mockImplementation(() => {});
});
afterEach(() => {
  vi.useRealTimers();
});

describe('useThreads — conversazione nuova (ISS-52)', () => {
  it('compare nell\'elenco al primo invio, in testa e col titolo provvisorio, senza ricaricare', async () => {
    const { requests } = mockBackend({
      'GET /v1/threads': () => jsonResponse([stored]),
      'GET /v1/health': () => jsonResponse({ status: 'ok' }),
    });
    const { result } = renderHook(() => useThreads());
    await waitFor(() => expect(result.current.threads).toHaveLength(1));
    const reads = requests.filter((r) => r.path === '/v1/threads').length;

    act(() => result.current.registerThread('thread_9', '  Prenota   un volo\ndi prova '));

    expect(result.current.threads.map((t) => [t.thread_id, t.title])).toEqual([
      ['thread_9', 'Prenota un volo di prova'],
      ['thr-1', 'Backup del NAS'],
    ]);
    expect(requests.filter((r) => r.path === '/v1/threads').length).toBe(reads);
    expect(result.current.isMissingThread('thread_9')).toBe(false);
  });

  it('un titolo provvisorio lungo è accorciato', async () => {
    mockBackend({ 'GET /v1/threads': () => jsonResponse([]), 'GET /v1/health': () => jsonResponse({ status: 'ok' }) });
    const { result } = renderHook(() => useThreads());
    await waitFor(() => expect(result.current.isLoadingThreads).toBe(false));
    act(() => result.current.registerThread('thread_9', 'a'.repeat(200)));
    expect(result.current.threads[0].title).toHaveLength(60);
    expect(result.current.threads[0].title!.endsWith('…')).toBe(true);
  });

  it('una lettura dell\'elenco che non contiene ancora la conversazione non la fa sparire; quando c\'è, vale quella del backend', async () => {
    let list: object[] = [stored];
    mockBackend({ 'GET /v1/threads': () => jsonResponse(list), 'GET /v1/health': () => jsonResponse({ status: 'ok' }) });
    const { result } = renderHook(() => useThreads());
    await waitFor(() => expect(result.current.threads).toHaveLength(1));
    act(() => result.current.registerThread('thread_9', 'Domanda'));

    await act(() => result.current.loadThreads());
    expect(result.current.threads.map((t) => t.thread_id)).toEqual(['thread_9', 'thr-1']);

    list = [{ thread_id: 'thread_9', title: 'Titolo generato', last_message: 'Risposta', checkpoint_count: 1 }, stored];
    await act(() => result.current.loadThreads());
    expect(result.current.threads.map((t) => [t.thread_id, t.title])).toEqual([
      ['thread_9', 'Titolo generato'],
      ['thr-1', 'Backup del NAS'],
    ]);
  });

  it('a fine turno l\'elenco si rilegge subito e di nuovo dopo qualche secondo, per il titolo generato', async () => {
    const { requests } = mockBackend({ 'GET /v1/threads': () => jsonResponse([stored]), 'GET /v1/health': () => jsonResponse({ status: 'ok' }) });
    const { result } = renderHook(() => useThreads());
    await waitFor(() => expect(result.current.threads).toHaveLength(1));
    const reads = () => requests.filter((r) => r.path === '/v1/threads').length;
    const initial = reads();

    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    await act(async () => result.current.refreshAfterTurn());
    expect(reads()).toBe(initial + 1);

    await act(() => vi.advanceTimersByTimeAsync(5_000));
    expect(reads()).toBe(initial + 1);
    await act(() => vi.advanceTimersByTimeAsync(1_500));
    expect(reads()).toBe(initial + 2);
  });

  it('due turni ravvicinati non accumulano riletture ritardate', async () => {
    const { requests } = mockBackend({ 'GET /v1/threads': () => jsonResponse([stored]), 'GET /v1/health': () => jsonResponse({ status: 'ok' }) });
    const { result } = renderHook(() => useThreads());
    await waitFor(() => expect(result.current.threads).toHaveLength(1));
    const initial = requests.filter((r) => r.path === '/v1/threads').length;

    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    await act(async () => result.current.refreshAfterTurn());
    await act(() => vi.advanceTimersByTimeAsync(3_000));
    await act(async () => result.current.refreshAfterTurn());
    await act(() => vi.advanceTimersByTimeAsync(10_000));

    // due riletture immediate e una sola ritardata
    expect(requests.filter((r) => r.path === '/v1/threads').length).toBe(initial + 3);
  });
});
