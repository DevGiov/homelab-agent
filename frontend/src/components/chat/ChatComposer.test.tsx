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

describe('ChatComposer: comandi con la barra', () => {
  afterEach(cleanup);

  const renderWithCommand = (onCommand: (text: string) => boolean) => {
    const onSend = vi.fn();
    render(
      <ChatComposer attachments={attachments} isLoading={false} isPaused={false} textOnlyModel={null} onSend={onSend} onOpenImage={vi.fn()} onCommand={onCommand} />,
    );
    return { onSend, box: screen.getByRole('textbox', { name: 'Messaggio' }) as HTMLTextAreaElement };
  };

  it('un comando eseguito non diventa un messaggio e svuota il campo', () => {
    const onCommand = vi.fn().mockReturnValue(true);
    const { onSend, box } = renderWithCommand(onCommand);
    fireEvent.change(box, { target: { value: '/compact' } });
    fireEvent.keyDown(box, { key: 'Enter' });
    expect(onCommand).toHaveBeenCalledWith('/compact');
    expect(onSend).not.toHaveBeenCalled();
    expect(box.value).toBe('');
  });

  it('un testo che non è un comando va avanti come messaggio, col campo che si svuota', () => {
    const onCommand = vi.fn().mockReturnValue(false);
    const { onSend, box } = renderWithCommand(onCommand);
    fireEvent.change(box, { target: { value: '/etc/hosts cos\'è?' } });
    fireEvent.keyDown(box, { key: 'Enter' });
    expect(onSend).toHaveBeenCalledWith("/etc/hosts cos'è?");
    expect(box.value).toBe('');
  });

  it('con un\'immagine allegata il testo non è mai un comando', () => {
    const onCommand = vi.fn().mockReturnValue(true);
    const withImage = { ...attachments, images: [{ id: '1', name: 'a.png', dataUrl: 'data:image/png;base64,AA' }] } as unknown as ImageAttachments;
    const onSend = vi.fn();
    render(<ChatComposer attachments={withImage} isLoading={false} isPaused={false} textOnlyModel={null} onSend={onSend} onOpenImage={vi.fn()} onCommand={onCommand} />);
    const box = screen.getByRole('textbox', { name: 'Messaggio' });
    fireEvent.change(box, { target: { value: '/compact' } });
    fireEvent.keyDown(box, { key: 'Enter' });
    expect(onCommand).not.toHaveBeenCalled();
    expect(onSend).toHaveBeenCalledWith('/compact');
  });
});

describe('ChatComposer: «Migliora la richiesta»', () => {
  afterEach(cleanup);

  const setup = (onImprove: (text: string) => Promise<{ prompt: string; question: string | null } | null>) => {
    const onSend = vi.fn();
    render(
      <ChatComposer attachments={attachments} isLoading={false} isPaused={false} textOnlyModel={null} onSend={onSend} onOpenImage={vi.fn()} onImprove={onImprove} />,
    );
    const box = screen.getByRole('textbox', { name: 'Messaggio' }) as HTMLTextAreaElement;
    return { box, onSend };
  };
  const button = () => screen.queryByRole('button', { name: 'Migliora la richiesta' });
  const improve = async (box: HTMLTextAreaElement, text: string) => {
    fireEvent.change(box, { target: { value: text } });
    await act(async () => fireEvent.click(button()!));
  };

  it('compare solo con del testo, sostituisce il testo senza inviarlo e si può annullare', async () => {
    const onImprove = vi.fn().mockResolvedValue({ prompt: 'Cerca una RTX 2070 usata.', question: null });
    const { box, onSend } = setup(onImprove);
    expect(button()).toBeNull();
    await improve(box, ' cerca 2070 ');
    expect(onImprove).toHaveBeenCalledWith('cerca 2070');
    expect(box.value).toBe('Cerca una RTX 2070 usata.');
    expect(onSend).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: 'Torna al mio testo' }));
    expect(box.value).toBe('cerca 2070');
    expect(screen.queryByRole('status')).toBeNull();
  });

  it('se manca un dato mostra la domanda e lascia il testo', async () => {
    const { box } = setup(async () => ({ prompt: 'Elimina', question: 'Che cosa devo eliminare?' }));
    await improve(box, 'eliminalo');
    expect(box.value).toBe('eliminalo');
    expect(screen.getByRole('status').textContent).toContain('Che cosa devo eliminare?');
  });

  it('se non riesce, o se intanto il testo è cambiato, resta quello di chi scrive', async () => {
    const { box } = setup(async () => null);
    await improve(box, 'eliminalo');
    expect(box.value).toBe('eliminalo');
    cleanup();

    let answer!: (brief: { prompt: string; question: null }) => void;
    const late = setup(() => new Promise((resolve) => { answer = resolve; }));
    await improve(late.box, 'cerca');
    fireEvent.change(late.box, { target: { value: 'cerca una bici' } });
    await act(async () => answer({ prompt: 'Riscritta', question: null }));
    expect(late.box.value).toBe('cerca una bici');
  });

  it("dopo l'invio l'avviso sparisce", async () => {
    const { box, onSend } = setup(async () => ({ prompt: 'Riscritta', question: null }));
    await improve(box, 'x');
    await act(async () => fireEvent.keyDown(box, { key: 'Enter' }));
    expect(onSend).toHaveBeenCalledWith('Riscritta');
    expect(screen.queryByRole('status')).toBeNull();
  });
});

describe('ChatComposer: Invio', () => {
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  const setup = (touch: boolean) => {
    vi.stubGlobal('matchMedia', (query: string) => ({ matches: touch && query.includes('coarse'), addEventListener: vi.fn(), removeEventListener: vi.fn() }));
    const onSend = vi.fn();
    render(<ChatComposer attachments={attachments} isLoading={false} isPaused={false} textOnlyModel={null} onSend={onSend} onOpenImage={vi.fn()} />);
    const box = screen.getByRole('textbox', { name: 'Messaggio' }) as HTMLTextAreaElement;
    const type = (value: string) => {
      fireEvent.change(box, { target: { value } });
      box.setSelectionRange(value.length, value.length);
    };
    return { box, onSend, type };
  };

  it('sul telefono va a capo e manda solo il pulsante', () => {
    const { box, onSend, type } = setup(true);
    type('prima riga');
    // `true`: il campo fa da sé, cioè va a capo
    expect(fireEvent.keyDown(box, { key: 'Enter' })).toBe(true);
    expect(onSend).not.toHaveBeenCalled();
    expect(box.getAttribute('enterkeyhint')).toBe('enter');
    type('prima riga\nseconda');
    fireEvent.click(screen.getByRole('button', { name: 'Invia' }));
    expect(onSend).toHaveBeenCalledWith('prima riga\nseconda');
  });

  it('con la tastiera manda; un elenco continua, e una voce vuota lo chiude', () => {
    const { box, onSend, type } = setup(false);
    type('Da fare\n- latte');
    fireEvent.keyDown(box, { key: 'Enter' });
    expect(box.value).toBe('Da fare\n- latte\n- ');
    fireEvent.keyDown(box, { key: 'Enter' });
    expect(box.value).toBe('Da fare\n- latte\n');
    expect(onSend).not.toHaveBeenCalled();
    fireEvent.keyDown(box, { key: 'Enter' });
    expect(onSend).toHaveBeenCalledWith('Da fare\n- latte');
  });

  it('confermare una parola composta non manda', () => {
    const { box, onSend, type } = setup(false);
    type('perché');
    fireEvent.keyDown(box, { key: 'Enter', isComposing: true });
    fireEvent.keyDown(box, { key: 'Enter', keyCode: 229 });
    expect(onSend).not.toHaveBeenCalled();
  });
});

describe('ChatComposer: inizio di un messaggio', () => {
  afterEach(cleanup);

  it('avvisa alla prima lettera, una volta per messaggio', () => {
    const onStart = vi.fn();
    render(<ChatComposer attachments={attachments} isLoading={false} isPaused={false} textOnlyModel={null} onSend={vi.fn()} onOpenImage={vi.fn()} onStart={onStart} />);
    const box = screen.getByRole('textbox', { name: 'Messaggio' });
    expect(onStart).not.toHaveBeenCalled();
    for (const value of ['c', 'ci', 'ciao']) fireEvent.change(box, { target: { value } });
    expect(onStart).toHaveBeenCalledTimes(1);
    fireEvent.change(box, { target: { value: '' } });
    fireEvent.change(box, { target: { value: 'altro' } });
    expect(onStart).toHaveBeenCalledTimes(2);
  });
});
