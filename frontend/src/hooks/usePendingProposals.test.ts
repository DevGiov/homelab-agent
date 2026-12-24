// Il numero sulla navigazione: si rilegge quando la pagina si vede, mai quando è nascosta.
import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { jsonResponse, mockBackend } from '../test/backend';
import { notifyProposalsChanged } from './proposalEvents';
import { PENDING_REFRESH_MS, usePendingProposals } from './usePendingProposals';

let visibility: DocumentVisibilityState;
let total: number;
let broken: boolean;

beforeEach(() => {
  visibility = 'visible';
  total = 3;
  broken = false;
  vi.useFakeTimers();
  Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => visibility });
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  Reflect.deleteProperty(document, 'visibilityState');
});

const wait = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));
const show = (state: DocumentVisibilityState) => {
  visibility = state;
  document.dispatchEvent(new Event('visibilitychange'));
};

function setup() {
  const backend = mockBackend({
    'GET /v1/proposals': () => (broken ? jsonResponse({ detail: 'x' }, 500) : jsonResponse({ proposals: [], total })),
  });
  const hook = renderHook(() => usePendingProposals());
  return { ...backend, ...hook };
}

describe('usePendingProposals', () => {
  it('legge subito il totale delle proposte in attesa, poi ogni minuto', async () => {
    const { result, requests } = setup();
    await wait(0);
    expect(result.current).toBe(3);
    expect(requests[0].search).toBe('?status=pending&limit=1');
    total = 5;
    await wait(PENDING_REFRESH_MS - 1);
    expect(requests).toHaveLength(1);
    await wait(1);
    expect(result.current).toBe(5);
  });

  it('nascosta non chiede niente; tornando visibile rilegge subito', async () => {
    const { result, requests } = setup();
    await wait(0);
    show('hidden');
    total = 8;
    await wait(PENDING_REFRESH_MS * 5);
    act(() => notifyProposalsChanged());
    await wait(0);
    expect(requests).toHaveLength(1);
    show('visible');
    await wait(0);
    expect(requests).toHaveLength(2);
    expect(result.current).toBe(8);
  });

  it('aperta già nascosta non chiede niente', async () => {
    visibility = 'hidden';
    const { requests } = setup();
    await wait(PENDING_REFRESH_MS * 3);
    expect(requests).toHaveLength(0);
  });

  it('una decisione presa nella pagina rilegge il numero', async () => {
    const { result } = setup();
    await wait(0);
    total = 2;
    act(() => notifyProposalsChanged());
    await wait(0);
    expect(result.current).toBe(2);
  });

  it('un errore non si vede e non azzera il numero', async () => {
    const log = vi.spyOn(console, 'error');
    const { result } = setup();
    await wait(0);
    broken = true;
    await wait(PENDING_REFRESH_MS);
    expect(result.current).toBe(3);
    expect(log).not.toHaveBeenCalled();
  });

  it('smontato non chiede più niente', async () => {
    const { requests, unmount } = setup();
    await wait(0);
    unmount();
    await wait(PENDING_REFRESH_MS * 3);
    expect(requests).toHaveLength(1);
  });
});
