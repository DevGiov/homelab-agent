import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { jsonResponse, mockBackend } from '../../test/backend';
import { ThemeProvider } from '../../theme/ThemeContext';
import { Chat } from './Chat';

vi.mock('../tasks/TasksButton', () => ({ TasksButton: () => null }));
vi.mock('../projects/ProjectThreadLabel', () => ({ ProjectThreadLabel: () => null }));

const { speaker, microphone, openMicrophone } = vi.hoisted(() => ({
  speaker: {
    play: vi.fn(), hold: vi.fn(), resume: vi.fn(), clear: vi.fn(), close: vi.fn(),
    prepareElement: vi.fn(), useElement: vi.fn(), useDirect: vi.fn(), setOutput: vi.fn(), path: 'direct', sampleRate: 48000,
  },
  microphone: { setMuted: vi.fn(), stop: vi.fn(), setInput: vi.fn(), deviceId: '', sampleRate: 48000 },
  openMicrophone: vi.fn(),
}));
vi.mock('../../utils/callAudio', () => ({ CallSpeaker: vi.fn(function () { return speaker; }), openMicrophone }));

class FakeSocket extends EventTarget {
  static readonly OPEN = 1;
  static last: FakeSocket;
  readyState = 1;
  sent: unknown[] = [];
  onmessage: ((e: { data: unknown }) => void) | null = null;
  onclose: (() => void) | null = null;
  readonly url: URL;
  constructor(url: URL) {
    super();
    this.url = url;
    FakeSocket.last = this;
    setTimeout(() => this.dispatchEvent(new Event('open')));
  }
  send(data: unknown) {
    this.sent.push(typeof data === 'string' ? JSON.parse(data) : data);
  }
  close() {
    this.readyState = 3;
    this.onclose?.();
  }
}

const event = (data: object | ArrayBuffer) => act(async () => FakeSocket.last.onmessage?.({ data: data instanceof ArrayBuffer ? data : JSON.stringify(data) }));
const bar = () => screen.queryByRole('group', { name: 'Chiamata in corso' });

function setup(speak = true) {
  mockBackend({
    'GET /v1/models': () => jsonResponse({ providers: [], default: null }),
    'GET /v1/voice': () => jsonResponse({ listen: true, speak, max_seconds: 300 }),
    'GET /v1/threads/t1/context': () => jsonResponse({}, 404),
    'GET /v1/threads/t2/context': () => jsonResponse({}, 404),
  });
  const onCallTurn = vi.fn();
  const view = (threadId: string | null) => (
    <ThemeProvider>
      <Chat currentThreadId={threadId} messages={[]} onSendMessage={vi.fn()} onCallTurn={onCallTurn} isLoading={false} error={null} onClearError={() => {}} />
    </ThemeProvider>
  );
  const rendered = render(view(null));
  return { onCallTurn, open: (threadId: string | null) => rendered.rerender(view(threadId)) };
}

async function call() {
  fireEvent.click(await screen.findByRole('button', { name: 'Chiama' }));
  await waitFor(() => expect(FakeSocket.last?.sent).toHaveLength(1));
}

describe('Chat: la chiamata', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    Element.prototype.scrollIntoView = vi.fn();
    openMicrophone.mockResolvedValue(microphone);
    (FakeSocket as { last?: FakeSocket }).last = undefined;
    vi.stubGlobal('WebSocket', FakeSocket);
    vi.stubGlobal('MediaRecorder', class {});
    vi.stubGlobal('navigator', { userAgent: 'jsdom', mediaDevices: { getUserMedia: vi.fn() } });
  });
  afterEach(cleanup);

  it('il microfono silenziato mentre si apre nasce silenziato', async () => {
    let opened: (m: typeof microphone) => void = () => {};
    openMicrophone.mockReturnValue(new Promise((resolve) => (opened = resolve)));
    setup();
    fireEvent.click(await screen.findByRole('button', { name: 'Chiama' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Silenzia il microfono' }));
    await act(async () => opened(microphone));
    expect(microphone.setMuted.mock.calls).toEqual([[true]]);
    fireEvent.click(screen.getByRole('button', { name: 'Riattiva il microfono' }));
    expect(microphone.setMuted).toHaveBeenLastCalledWith(false);
  });

  it('un microfono scollegato chiude la chiamata e lo dice', async () => {
    setup();
    await call();
    act(() => openMicrophone.mock.calls[0][1]());
    expect(bar()).toBeNull();
    expect(await screen.findByText(/Il microfono si è scollegato/)).toBeTruthy();
  });

  it('senza una voce il pulsante non c\'è', async () => {
    setup(false);
    await screen.findByRole('button', { name: 'Detta il messaggio' });
    expect(screen.queryByRole('button', { name: 'Chiama' })).toBeNull();
  });

  it('manda il microfono, mostra a chi tocca e suona la risposta', async () => {
    const { onCallTurn } = setup();
    await call();
    expect(String(FakeSocket.last.url)).toMatch(/^ws:.*\/v1\/voice\/call$/);
    expect(FakeSocket.last.sent[0]).toMatchObject({ type: 'start', thread_id: null, sensitivity: 'public' });
    const chunk = new ArrayBuffer(4);
    openMicrophone.mock.calls[0][0](chunk);
    expect(FakeSocket.last.sent[1]).toBe(chunk);
    expect(screen.queryByRole('button', { name: 'Detta il messaggio' })).toBeNull(); // il microfono è della chiamata

    await event({ type: 'state', state: 'listening' });
    expect(screen.getByText('Ti ascolto')).toBeTruthy();
    await event({ type: 'ignored', text: 'Grazie.' });
    expect(screen.getByText(/Ignorato: «Grazie\.»/)).toBeTruthy();
    await event({ type: 'heard', text: 'che ore sono' });
    expect(screen.queryByText(/Ignorato/)).toBeNull();
    expect(screen.queryByText(/Sentito/)).toBeNull();
    await event({ type: 'heard', text: 'che ore sono', original: 'che ora sono' });
    expect(screen.getByText('Sentito: «che ora sono»')).toBeTruthy(); // una correzione si vede
    await event({ type: 'turn', thread_id: 't1' });
    expect(onCallTurn).toHaveBeenCalledWith('t1', 'che ore sono');
    await event({ type: 'audio', rate: 22050 });
    const pcm = new ArrayBuffer(8);
    await event(pcm);
    expect(speaker.play).toHaveBeenCalledWith(pcm, 22050);
    for (const type of ['hold', 'resume', 'clear'] as const) {
      await event({ type });
      expect(speaker[type]).toHaveBeenCalledOnce();
    }
  });

  it('resta aperta nella conversazione che ha creato e si chiude aprendone un\'altra', async () => {
    const { open } = setup();
    await call();
    await event({ type: 'turn', thread_id: 't1' });
    open('t1');
    expect(bar()).toBeTruthy();
    open('t2');
    expect(bar()).toBeNull();
    expect(FakeSocket.last.sent.at(-1)).toEqual({ type: 'end' });
    expect(microphone.stop).toHaveBeenCalledOnce();
  });

  it('dice nella barra quando l\'audio della chiamata si conserva', async () => {
    setup();
    await call();
    const note = () => screen.queryByText('Audio conservato per un giorno');
    await event({ type: 'ready', keeps_audio: false });
    expect(note()).toBeNull();
    await event({ type: 'ready', keeps_audio: true });
    await event({ type: 'state', state: 'listening' });
    expect(note()).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Chiudi la chiamata' }));
    expect(note()).toBeNull();
  });

  it('silenzia il microfono e chiude', async () => {
    setup();
    await call();
    fireEvent.click(screen.getByRole('button', { name: 'Silenzia il microfono' }));
    expect(microphone.setMuted).toHaveBeenCalledWith(true);
    fireEvent.click(screen.getByRole('button', { name: 'Chiudi la chiamata' }));
    expect(bar()).toBeNull();
    expect(speaker.close).toHaveBeenCalledOnce();
    expect(screen.queryByText(/è caduta/)).toBeNull();
  });

  it('dice perché non parte o perché è finita', async () => {
    setup();
    await call();
    await event({ type: 'error', message: 'Chiave API mancante o non valida.' });
    expect(bar()).toBeNull();
    expect(screen.getByText('Chiave API mancante o non valida.')).toBeTruthy();
    openMicrophone.mockRejectedValue(new DOMException('no', 'NotAllowedError'));
    fireEvent.click(screen.getByRole('button', { name: 'Chiama' }));
    expect(await screen.findByText(/Il microfono è bloccato/)).toBeTruthy();
    expect(bar()).toBeNull();
  });

  it('una caduta della rete si dice', async () => {
    setup();
    await call();
    await act(async () => FakeSocket.last.close());
    expect(screen.getByText(/La chiamata è caduta/)).toBeTruthy();
  });
});
