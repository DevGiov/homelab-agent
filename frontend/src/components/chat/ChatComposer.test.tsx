import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ImageAttachments } from '../../hooks/useImageAttachments';
import { ChatComposer } from './ChatComposer';

const attachments = { images: [], isProcessing: false, addFiles: vi.fn(), remove: vi.fn(), clear: vi.fn() } as unknown as ImageAttachments;

const renderComposer = (onSend = vi.fn()) => {
  render(
    <ChatComposer
      attachments={attachments}
      isLoading
      isPaused={false}
      textOnlyModel={null}
      onSend={onSend}
      onStop={vi.fn()}
      onPause={vi.fn()}
      onResume={vi.fn()}
      onOpenImage={vi.fn()}
    />,
  );
  return onSend;
};

describe('ChatComposer durante un turno', () => {
  afterEach(cleanup);

  it('casella e allegati restano attivi; Invia compare solo con del testo accanto a Pausa e Stop', () => {
    renderComposer();
    const box = screen.getByRole('textbox', { name: 'Messaggio' }) as HTMLTextAreaElement;
    expect(box.disabled).toBe(false);
    expect((screen.getByTitle(/Allega immagine/) as HTMLButtonElement).disabled).toBe(false);
    expect(screen.getByTitle('Metti in pausa')).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Invia' })).toBeNull();

    fireEvent.change(box, { target: { value: 'poi fai anche questo' } });
    expect(screen.getByRole('button', { name: 'Invia' })).toBeTruthy();
    expect(screen.getByTitle('Interrompi esecuzione')).toBeTruthy();
  });

  it('Invio e il pulsante Invia mandano il messaggio, che va in coda', () => {
    const onSend = renderComposer();
    const box = screen.getByRole('textbox', { name: 'Messaggio' }) as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: 'primo' } });
    fireEvent.keyDown(box, { key: 'Enter' });
    expect(onSend).toHaveBeenLastCalledWith('primo');
    expect(box.value).toBe('');

    fireEvent.change(box, { target: { value: 'secondo' } });
    fireEvent.click(screen.getByRole('button', { name: 'Invia' }));
    expect(onSend).toHaveBeenLastCalledWith('secondo');
  });

  it("con un'altra conversazione al lavoro la casella e l'allegato sono chiusi", () => {
    render(
      <ChatComposer attachments={attachments} isLoading isBusyElsewhere isPaused={false} textOnlyModel={null} onSend={vi.fn()} onOpenImage={vi.fn()} />,
    );
    expect((screen.getByRole('textbox', { name: 'Messaggio' }) as HTMLTextAreaElement).disabled).toBe(true);
    expect((screen.getByTitle(/Allega immagine/) as HTMLButtonElement).disabled).toBe(true);
  });
});
