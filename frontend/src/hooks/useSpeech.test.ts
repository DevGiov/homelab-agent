import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { openSpeech } from '../api/voice';
import { ApiError } from '../api/http';
import { useSpeech } from './useSpeech';

vi.mock('../api/voice', () => ({ openSpeech: vi.fn() }));

const contexts: FakeAudio[] = [];
class FakeAudio {
  currentTime = 0;
  destination = {};
  started: { at: number; duration: number }[] = [];
  close = vi.fn(async () => {});
  constructor() {
    contexts.push(this);
  }
  createBuffer(_channels: number, length: number, rate: number) {
    return { duration: length / rate, copyToChannel: vi.fn() };
  }
  createBufferSource() {
    const source = { buffer: null as { duration: number } | null, connect: vi.fn(), start: (at: number) => this.started.push({ at, duration: source.buffer!.duration }) };
    return source;
  }
}

/** Uno stream che resta aperto finché il test non lo chiude. */
const stream = () => {
  let controller!: ReadableStreamDefaultController<Uint8Array<ArrayBuffer>>;
  const body = new ReadableStream<Uint8Array<ArrayBuffer>>({ start: (c) => void (controller = c) });
  return { body, push: (samples: number) => controller.enqueue(new Uint8Array(samples * 2)), end: () => controller.close() };
};

const flush = () => act(async () => { await new Promise((r) => setTimeout(r, 0)); });

describe('useSpeech', () => {
  beforeEach(() => {
    contexts.length = 0;
    vi.stubGlobal('AudioContext', FakeAudio);
  });
  afterEach(cleanup);

  it('mette in fila i pezzi, e alla fine torna in silenzio', async () => {
    const s = stream();
    vi.mocked(openSpeech).mockResolvedValue({ body: s.body, sampleRate: 1000 });
    const { result } = renderHook(() => useSpeech(vi.fn()));
    act(() => void result.current.speak('a1', 'ciao', 'internal'));
    expect(result.current.speaking).toEqual({ id: 'a1', state: 'loading' });
    s.push(20);
    s.push(10);
    await waitFor(() => expect(contexts[0].started).toHaveLength(2));
    expect(result.current.speaking).toEqual({ id: 'a1', state: 'playing' });
    const [first, second] = contexts[0].started;
    expect(second.at).toBeCloseTo(first.at + 0.02);
    contexts[0].currentTime = 1;
    s.end();
    await waitFor(() => expect(result.current.speaking).toBeNull());
    expect(contexts[0].close).toHaveBeenCalled();
  });

  it('fermarla chiude la richiesta senza errori, e una nuova lettura ferma la precedente', async () => {
    const onError = vi.fn();
    vi.mocked(openSpeech).mockImplementation(
      (_text, _level, signal) => new Promise((_, reject) => signal.addEventListener('abort', () => reject(new DOMException('', 'AbortError')))),
    );
    const { result } = renderHook(() => useSpeech(onError));
    act(() => void result.current.speak('a1', 'uno'));
    act(() => void result.current.speak('a2', 'due'));
    await flush();
    expect(result.current.speaking?.id).toBe('a2');
    expect(contexts[0].close).toHaveBeenCalled();
    act(() => result.current.stop());
    await flush();
    expect(result.current.speaking).toBeNull();
    expect(onError).not.toHaveBeenCalled();
  });

  it("dice perché non riesce", async () => {
    const onError = vi.fn();
    vi.mocked(openSpeech).mockRejectedValue(new ApiError(502, null, 'Ora non riesco a leggere ad alta voce.'));
    const { result } = renderHook(() => useSpeech(onError));
    await act(() => result.current.speak('a1', 'uno'));
    expect(onError).toHaveBeenCalledWith('Ora non riesco a leggere ad alta voce.');
    expect(result.current.speaking).toBeNull();
  });
});
