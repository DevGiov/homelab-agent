import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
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

describe('ChatComposer: invio rifiutato e accessibilità', () => {
  afterEach(cleanup);

  const setup = (onSend: (text: string) => boolean | void | Promise<boolean | void>, props: { isLoading?: boolean; isPaused?: boolean } = {}) => {
    render(
      <ChatComposer attachments={attachments} isLoading={props.isLoading ?? false} isPaused={props.isPaused ?? false} textOnlyModel={null} onSend={onSend} onOpenImage={vi.fn()} />,
    );
    const box = screen.getByRole('textbox', { name: 'Messaggio' }) as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: 'ciao' } });
    return box;
  };

  it('se onSend risponde false (Annulla sul cambio di modello) il testo resta nel campo', () => {
    const box = setup(() => false);
    fireEvent.keyDown(box, { key: 'Enter' });
    expect(box.value).toBe('ciao');
  });

  it('se onSend risponde con una promessa false il testo resta, con true si svuota', async () => {
    let answer = false;
    const box = setup(() => Promise.resolve(answer));
    await act(async () => {
      fireEvent.keyDown(box, { key: 'Enter' });
    });
    expect(box.value).toBe('ciao');

    answer = true;
    await act(async () => {
      fireEvent.keyDown(box, { key: 'Enter' });
    });
    await waitFor(() => expect(box.value).toBe(''));
  });

  it('mentre l\'invio aspetta la conferma un secondo Invio non parte, e il testo digitato nel frattempo resta', async () => {
    let resolve!: (v: boolean) => void;
    const onSend = vi.fn(() => new Promise<boolean>((r) => (resolve = r)));
    const box = setup(onSend);
    fireEvent.keyDown(box, { key: 'Enter' });
    fireEvent.keyDown(box, { key: 'Enter' });
    expect(onSend).toHaveBeenCalledTimes(1);

    fireEvent.change(box, { target: { value: 'ciao, anzi altro' } });
    await act(async () => resolve(true));
    expect(box.value).toBe('ciao, anzi altro');
  });

  it('un invio che non risponde nulla svuota subito il campo come prima', () => {
    const box = setup(() => undefined);
    fireEvent.keyDown(box, { key: 'Enter' });
    expect(box.value).toBe('');
  });

  it('Invia e Allega hanno un nome accessibile a riposo', () => {
    setup(vi.fn());
    expect(screen.getByRole('button', { name: 'Invia' })).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Allega immagine' })).toBeTruthy();
  });

  it('durante un turno Pausa, Interrompi e Invia hanno un nome; Pausa è un pulsante a due stati', () => {
    setup(vi.fn(), { isLoading: true });
    expect(screen.getByRole('button', { name: 'Interrompi' })).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Invia' })).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Pausa' }).getAttribute('aria-pressed')).toBe('false');
  });

  it('in pausa il pulsante si chiama Riprendi ed è premuto', () => {
    setup(vi.fn(), { isLoading: true, isPaused: true });
    expect(screen.getByRole('button', { name: 'Riprendi' }).getAttribute('aria-pressed')).toBe('true');
  });

  it('con immagini allegate "+ Altro" e la rimozione hanno un nome', () => {
    const withImages = { ...attachments, images: [{ id: 'i1', name: 'foto.png', dataUrl: 'data:image/png;base64,AA' }] } as unknown as ImageAttachments;
    render(<ChatComposer attachments={withImages} isLoading={false} isPaused={false} textOnlyModel={null} onSend={vi.fn()} onOpenImage={vi.fn()} />);
    expect(screen.getByRole('button', { name: "Allega un'altra immagine" })).toBeTruthy();
    expect(screen.getByRole('button', { name: "Rimuovi l'immagine foto.png" })).toBeTruthy();
  });
});
