// `/note` nella chat: un appunto senza turno e senza messaggio.
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { jsonResponse, mockBackend } from '../../test/backend';
import { note } from '../../test/notes';
import { ThemeProvider } from '../../theme/ThemeContext';
import { Chat } from './Chat';

vi.mock('../tasks/TasksButton', () => ({ TasksButton: () => null }));
vi.mock('../projects/ProjectThreadLabel', () => ({ ProjectThreadLabel: () => null }));

interface Options {
  create?: () => Response | Promise<Response>;
  isLoading?: boolean;
  incognito?: boolean;
}

function setup({ create, isLoading = false, incognito }: Options = {}) {
  const backend = mockBackend({
    'POST /v1/notes': () => (create ? create() : jsonResponse({ note: note(), created: true }, 201)),
  });
  const onSendMessage = vi.fn().mockResolvedValue(undefined);
  render(
    <ThemeProvider>
      <Chat currentThreadId="t1" incognitoThread={incognito} messages={[]} onSendMessage={onSendMessage} isLoading={isLoading} error={null} onClearError={() => {}} />
    </ThemeProvider>,
  );
  const posts = () => backend.requests.filter((r) => r.method === 'POST');
  return { ...backend, posts, onSendMessage };
}

const box = () => screen.getByRole('textbox', { name: 'Messaggio' }) as HTMLTextAreaElement;
const type = (text: string) => {
  fireEvent.change(box(), { target: { value: text } });
  fireEvent.keyDown(box(), { key: 'Enter' });
};

beforeEach(() => {
  vi.spyOn(console, 'warn').mockImplementation(() => {});
  Element.prototype.scrollIntoView = vi.fn();
});
afterEach(() => {
  cleanup();
  window.history.replaceState(null, '', '/');
});

describe('Chat: comando /note', () => {
  it('salva l’appunto senza turno né messaggio, svuota il campo e lascia il link', async () => {
    const { posts, onSendMessage } = setup();
    type('/note comprare le viti');
    expect(await screen.findByText('Appunto salvato.')).toBeTruthy();
    expect(posts().map((r) => [r.path, r.body])).toEqual([['/v1/notes', { text: 'comprare le viti' }]]);
    expect(onSendMessage).not.toHaveBeenCalled();
    expect(box().value).toBe('');
    const link = screen.getByRole('link', { name: 'Vedi gli appunti' });
    expect(link.getAttribute('href')).toBe('/progetti?scheda=appunti');
    fireEvent.click(link);
    expect(window.location.pathname + window.location.search).toBe('/progetti?scheda=appunti');
  });

  it('c’era già: lo dice', async () => {
    setup({ create: () => jsonResponse({ note: note(), created: false }) });
    type('/note comprare le viti');
    expect(await screen.findByText("C'era già tra gli appunti.")).toBeTruthy();
  });

  it('senza testo dice come si usa, e non chiama niente', async () => {
    const { posts, onSendMessage } = setup();
    type('/note');
    expect((await screen.findByRole('alert')).textContent).toContain('/note comprare le viti');
    expect(posts()).toHaveLength(0);
    expect(onSendMessage).not.toHaveBeenCalled();
    expect(box().value).toBe('/note');
  });

  it('non riuscito: il testo resta nel campo e si può riprovare', async () => {
    let broken = true;
    const { posts, onSendMessage } = setup({
      create: () => (broken ? jsonResponse({ detail: { code: 'invalid', message: 'Troppo lungo.' } }, 422) : jsonResponse({ note: note(), created: true }, 201)),
    });
    type('/note da tenere');
    expect((await screen.findByRole('alert')).textContent).toContain('Troppo lungo.');
    expect(box().value).toBe('/note da tenere');
    expect(onSendMessage).not.toHaveBeenCalled();
    broken = false;
    fireEvent.keyDown(box(), { key: 'Enter' });
    await waitFor(() => expect(box().value).toBe(''));
    expect(posts()).toHaveLength(2);
  });

  it('mentre salva, un secondo Invio non lo ripete e ciò che si scrive dopo resta', async () => {
    let answer!: (r: Response) => void;
    const { posts } = setup({ create: () => new Promise<Response>((resolve) => (answer = resolve)) });
    type('/note uno');
    fireEvent.keyDown(box(), { key: 'Enter' });
    await waitFor(() => expect(posts()).toHaveLength(1));
    fireEvent.change(box(), { target: { value: 'intanto scrivo altro' } });
    answer(jsonResponse({ note: note(), created: true }, 201));
    await screen.findByText('Appunto salvato.');
    expect(box().value).toBe('intanto scrivo altro');
    // Il messaggio cominciato fa preparare il modello; l'appunto resta uno
    expect(posts().filter((r) => r.path === '/v1/notes')).toHaveLength(1);
  });

  it('mentre l’assistente risponde funziona, senza mettere niente in coda', async () => {
    const { posts, onSendMessage } = setup({ isLoading: true });
    type('/note durante il turno');
    await screen.findByText('Appunto salvato.');
    expect(posts().map((r) => r.path)).toEqual(['/v1/notes']);
    expect(onSendMessage).not.toHaveBeenCalled();
  });

  it('in incognito funziona e dice che l’appunto è fuori dalla chat', async () => {
    const { posts } = setup({ incognito: true });
    type('/note segreto no');
    expect(await screen.findByText('Appunto salvato fuori da questa chat.')).toBeTruthy();
    expect(posts()).toHaveLength(1);
  });

  it('un percorso è un messaggio come gli altri', async () => {
    const { posts, onSendMessage } = setup();
    type('/etc/hosts cos’è?');
    await waitFor(() => expect(onSendMessage).toHaveBeenCalledTimes(1));
    expect(onSendMessage.mock.calls[0][0]).toBe('/etc/hosts cos’è?');
    expect(posts()).toHaveLength(0);
  });

  it('/help lo elenca, e il messaggio si legge intero', async () => {
    setup();
    type('/help');
    const text = await screen.findByText(/\/note <testo> salva/);
    expect(text.className).not.toContain('truncate');
  });
});
