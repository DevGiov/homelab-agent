import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { transcribe } from '../../api/voice';
import type { ImageAttachments } from '../../hooks/useImageAttachments';
import { ChatComposer } from './ChatComposer';

vi.mock('../../api/voice', () => ({ transcribe: vi.fn(), warmVoice: vi.fn() }));
vi.mock('../../utils/audio', async (original) => ({
  ...(await original<typeof import('../../utils/audio')>()),
  toSpeechWav: vi.fn(async (audio: Blob) => audio),
}));

const attachments = { images: [], isProcessing: false, addFiles: vi.fn(), remove: vi.fn(), clear: vi.fn() } as unknown as ImageAttachments;
const track = { stop: vi.fn() };

class FakeRecorder {
  mimeType = 'audio/webm';
  ondataavailable: ((e: { data: Blob }) => void) | null = null;
  onstop: (() => void) | null = null;
  start() {}
  stop() {
    this.ondataavailable?.({ data: new Blob(['x']) });
    this.onstop?.();
  }
}

const withMicrophone = (getUserMedia = vi.fn().mockResolvedValue({ getTracks: () => [track] })) => {
  vi.stubGlobal('MediaRecorder', FakeRecorder);
  vi.stubGlobal('navigator', Object.assign(Object.create(navigator), { mediaDevices: { getUserMedia } }));
};

const setup = (dictation: { maxSeconds: number; onError: () => void } | undefined = { maxSeconds: 300, onError: vi.fn() }) => {
  render(
    <ChatComposer attachments={attachments} isLoading={false} isPaused={false} textOnlyModel={null} onSend={vi.fn()} onOpenImage={vi.fn()} dictation={dictation} />,
  );
  return { box: screen.getByRole('textbox', { name: 'Messaggio' }) as HTMLTextAreaElement, onError: dictation?.onError };
};
const click = (name: string) => act(async () => void fireEvent.click(screen.getByRole('button', { name })));

describe('ChatComposer: dettatura', () => {
  beforeEach(() => {
    vi.mocked(transcribe).mockReset().mockResolvedValue('accendi la luce');
    track.stop.mockReset();
  });
  afterEach(cleanup);

  it('senza un modello per la voce il microfono non c\'è', () => {
    render(<ChatComposer attachments={attachments} isLoading={false} isPaused={false} textOnlyModel={null} onSend={vi.fn()} onOpenImage={vi.fn()} />);
    expect(screen.queryByRole('button', { name: 'Detta il messaggio' })).toBeNull();
  });

  it('il dettato si aggiunge al testo e il microfono si spegne', async () => {
    withMicrophone();
    const { box } = setup();
    fireEvent.change(box, { target: { value: 'Per favore' } });
    await click('Detta il messaggio');
    expect(screen.getByRole('status').textContent).toContain('Ti ascolto');
    await click('Ferma e trascrivi');
    expect(box.value).toBe('Per favore accendi la luce');
    expect(track.stop).toHaveBeenCalled();
    expect(screen.queryByRole('status')).toBeNull();
  });

  it('il dettato si controlla con la conversazione aperta e il modello scelto', async () => {
    withMicrophone();
    render(
      <ChatComposer attachments={attachments} isLoading={false} isPaused={false} textOnlyModel={null} onSend={vi.fn()} onOpenImage={vi.fn()} dictation={{ maxSeconds: 300, threadId: 't-1', provider: 'locale', model: 'm', onError: vi.fn() }} />,
    );
    await click('Detta il messaggio');
    await click('Ferma e trascrivi');
    expect(transcribe).toHaveBeenCalledWith(expect.any(Blob), { threadId: 't-1', provider: 'locale', model: 'm' });
  });

  it('annullare non trascrive niente', async () => {
    withMicrophone();
    const { box } = setup();
    await click('Detta il messaggio');
    await click('Annulla');
    expect(transcribe).not.toHaveBeenCalled();
    expect(track.stop).toHaveBeenCalled();
    expect(box.value).toBe('');
  });

  it('un permesso negato si spiega', async () => {
    withMicrophone(vi.fn().mockRejectedValue(new DOMException('', 'NotAllowedError')));
    const { onError } = setup();
    await click('Detta il messaggio');
    expect(onError).toHaveBeenCalledWith(expect.stringContaining('bloccato'));
    expect(screen.getByRole('button', { name: 'Detta il messaggio' })).toBeTruthy();
  });

  it('senza HTTPS propone un file, che si trascrive', async () => {
    const { box } = setup();
    const input = screen.getByLabelText('Registra o scegli un audio') as HTMLInputElement;
    const open = vi.spyOn(input, 'click');
    await click('Detta il messaggio');
    expect(open).toHaveBeenCalled();
    await act(async () => void fireEvent.change(input, { target: { files: [new File(['x'], 'nota.m4a')] } }));
    expect(box.value).toBe('accendi la luce');
  });

  it('una trascrizione non riuscita lascia il testo e lo dice', async () => {
    withMicrophone();
    vi.mocked(transcribe).mockRejectedValue(new Error('Non ho sentito parole in questo audio.'));
    const { box, onError } = setup();
    fireEvent.change(box, { target: { value: 'ciao' } });
    await click('Detta il messaggio');
    await click('Ferma e trascrivi');
    expect(box.value).toBe('ciao');
    expect(onError).toHaveBeenCalledWith('Non ho sentito parole in questo audio.');
  });
});
