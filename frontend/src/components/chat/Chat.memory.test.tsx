// «Memoria della chat» (docs/memory/CHAT_MODES_DESIGN.md, sezione 6): interruttori, conferme, riga sopra la chat
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { FormattedMessage } from '../../api/chat';
import { jsonResponse, mockBackend, type RecordedRequest } from '../../test/backend';
import { ThemeProvider } from '../../theme/ThemeContext';
import { Chat } from './Chat';

vi.mock('../tasks/TasksButton', () => ({ TasksButton: () => null }));
vi.mock('../projects/ProjectThreadLabel', () => ({ ProjectThreadLabel: () => <div data-testid="project-label" /> }));

const MODELS = {
  providers: [
    {
      name: 'llamacpp',
      display_name: 'llama-swap',
      kind: 'openai_compat',
      cloud: false,
      clearance: 'private',
      healthy: true,
      models: [{ id: 'Modello', is_vision: false, input_modalities: ['text'], is_loaded: true, context_window: 1000 }],
    },
  ],
  default: { provider: 'llamacpp', model: 'Modello' },
};

interface Server {
  isolated?: boolean;
  clean?: boolean;
  remembered?: number;
  /** Il PATCH risponde con questo errore. */
  patchFails?: boolean;
}

function setupBackend(server: Server = {}) {
  const state = { isolated: false, clean: false, remembered: 0, ...server };
  const backend = mockBackend(
    {
      'GET /v1/models': () => jsonResponse(MODELS),
      'GET /v1/voice': () => jsonResponse({ listen: true, speak: true, max_seconds: 60 }),
    },
    [
      [
        /^\/v1\/threads\/[^/]+\/modes$/,
        (req) => {
          if (req.method === 'PATCH') {
            if (state.patchFails) return jsonResponse({ detail: 'disco pieno' }, 500);
            state.isolated = req.body.isolated ?? state.isolated;
            state.clean = req.body.clean ?? state.clean;
            const forgotten = req.body.forget && req.body.isolated ? state.remembered : 0;
            state.remembered -= forgotten;
            return jsonResponse({ isolated: state.isolated, clean: state.clean, remembered: state.remembered, forgotten });
          }
          return jsonResponse({ isolated: state.isolated, clean: state.clean, remembered: state.remembered });
        },
      ],
    ],
  );
  return { ...backend, state };
}

const MESSAGES: FormattedMessage[] = [{ id: 'u1', sender: 'user', content: 'ciao', timestamp: '10:00' }];

function view(props: Partial<React.ComponentProps<typeof Chat>>) {
  return (
    <ThemeProvider>
      <Chat currentThreadId={null} messages={[]} onSendMessage={async () => {}} isLoading={false} error={null} onClearError={() => {}} onCallTurn={() => {}} {...props} />
    </ThemeProvider>
  );
}

function renderChat(props: Partial<React.ComponentProps<typeof Chat>> = {}) {
  const onSendMessage = vi.fn().mockResolvedValue(undefined);
  const onThreadModesSaved = vi.fn();
  const base = { onSendMessage, onThreadModesSaved, ...props };
  const utils = render(view(base));
  return { onSendMessage, onThreadModesSaved, rerender: (next: Partial<React.ComponentProps<typeof Chat>>) => utils.rerender(view({ ...base, ...next })) };
}

const openOptions = () => {
  if (!screen.queryByRole('dialog', { name: "Opzioni dell'invio" })) fireEvent.click(screen.getByRole('button', { name: 'Opzioni' }));
  return within(screen.getByRole('group', { name: 'Memoria della chat' }));
};
const toggle = (name: 'Isolata' | 'Pulita' | 'Incognito') => openOptions().getByRole('checkbox', { name: new RegExp(`^${name}`) }) as HTMLInputElement;
const states = () => (['Isolata', 'Pulita', 'Incognito'] as const).map((n) => [toggle(n).checked, toggle(n).disabled]);
const chips = () => screen.queryAllByTestId(/^option-change-/).map((c) => c.textContent);
const banner = () => screen.queryByTestId('memory-banner')?.textContent ?? null;
const send = (text: string) => {
  const box = screen.getByRole('textbox', { name: 'Messaggio' });
  fireEvent.change(box, { target: { value: text } });
  fireEvent.keyDown(box, { key: 'Enter' });
};
const patches = (requests: RecordedRequest[]) => requests.filter((r) => r.method === 'PATCH').map((r) => r.body);
const confirmDialog = () => screen.getByRole('alertdialog');
const answer = (name: string) => fireEvent.click(within(confirmDialog()).getByRole('button', { name }));
/** Una conversazione salvata, con le sue modalità già lette. */
async function savedChat(server: Server = {}) {
  const backend = setupBackend(server);
  const chat = renderChat({ currentThreadId: 't1', messages: MESSAGES });
  await waitFor(() => expect(toggle('Isolata').disabled).toBe(false));
  return { ...backend, ...chat };
}

beforeEach(() => {
  vi.spyOn(console, 'warn').mockImplementation(() => {});
  Element.prototype.scrollIntoView = vi.fn();
});
afterEach(cleanup);

describe('Memoria della chat: conversazione nuova', () => {
  it('ha i tre interruttori con i testi del contratto, tutti spenti, e nessuna riga sopra la chat', () => {
    setupBackend();
    renderChat();
    const group = screen.queryByRole('group', { name: 'Memoria della chat' }) ?? openOptions();
    expect(group).toBeTruthy();
    const panel = screen.getByRole('dialog', { name: "Opzioni dell'invio" });
    for (const text of [
      'Le altre chat e la memoria non leggono questa. Le azioni chiedono sempre conferma.',
      'Risponde senza usare profilo, ricordi e altre chat.',
      'Isolata e pulita, e non viene salvata.',
    ]) expect(panel.textContent).toContain(text);
    expect(states()).toEqual([[false, false], [false, false], [false, false]]);
    // Il testo spiega l'interruttore anche a un lettore di schermo
    const hint = document.getElementById(toggle('Pulita').getAttribute('aria-describedby')!);
    expect(hint?.textContent).toContain('Risponde senza usare profilo');
    // Il bersaglio al tocco è tutta la riga, spiegazione compresa
    fireEvent.click(hint!);
    expect(toggle('Pulita').checked).toBe(true);
    fireEvent.click(hint!);
    expect(banner()).toBeNull();
  });

  it('Incognito accende Isolata e Pulita e le ferma; il messaggio parte in incognito senza le altre due', () => {
    setupBackend();
    const { onSendMessage } = renderChat();
    fireEvent.click(toggle('Pulita'));
    fireEvent.click(toggle('Incognito'));
    expect(states()).toEqual([[true, true], [true, true], [true, false]]);
    expect(chips()).toEqual(['Incognito']);
    expect(banner()).toBe('Incognito: non si salva e non tocca le altre chat.');
    expect(screen.queryByTestId('project-label')).toBeNull();
    expect(screen.queryByRole('button', { name: /^Chiama$/ })).toBeNull();
    send('domanda');
    const sent = onSendMessage.mock.calls[0][1];
    expect(sent.incognito).toBe(true);
    expect(sent).not.toHaveProperty('isolated');
    expect(sent).not.toHaveProperty('clean');
  });

  it('Isolata e Pulita partono con il primo messaggio, con chip e riga per ciascuna combinazione', () => {
    const { requests } = setupBackend();
    const { onSendMessage } = renderChat();
    fireEvent.click(toggle('Isolata'));
    expect(banner()).toBe('Isolata: le altre chat e la memoria non leggono questa.');
    expect(chips()).toEqual(['Isolata']);
    fireEvent.click(toggle('Pulita'));
    expect(banner()).toBe('Isolata e pulita: non scambia nulla con le altre chat.');
    expect(chips()).toEqual(['Isolata', 'Pulita']);
    fireEvent.click(toggle('Isolata'));
    expect(banner()).toBe('Pulita: risponde senza profilo, ricordi e altre chat.');
    fireEvent.click(toggle('Isolata'));
    send('domanda');
    expect(onSendMessage.mock.calls[0][1]).toMatchObject({ isolated: true, clean: true, incognito: false });
    expect(requests.some((r) => r.path.includes('/modes'))).toBe(false);
  });

  it('senza modalità il messaggio non porta isolated né clean, e la chiamata si offre; con una modalità no', async () => {
    setupBackend();
    const { onSendMessage } = renderChat();
    const call = () => screen.queryByRole('button', { name: /^Chiama$/ });
    await waitFor(() => expect(call()).toBeTruthy());
    fireEvent.click(toggle('Pulita'));
    expect(call()).toBeNull();
    fireEvent.click(toggle('Pulita'));
    send('domanda');
    const sent = onSendMessage.mock.calls[0][1];
    expect(sent.incognito).toBe(false);
    expect(sent).not.toHaveProperty('isolated');
    expect(sent).not.toHaveProperty('clean');
  });

  it('il primo messaggio tiene le modalità, che a turno finito si rileggono dalla conversazione', async () => {
    const backend = setupBackend();
    const chat = renderChat();
    fireEvent.click(toggle('Isolata'));
    send('domanda');
    chat.rerender({ currentThreadId: 'thread_1', messages: MESSAGES, isLoading: true });
    expect(toggle('Isolata').checked).toBe(true);
    await new Promise((r) => setTimeout(r, 20));
    expect(backend.requests.some((r) => r.path.includes('/modes'))).toBe(false);
    // Il backend ha salvato altro: fa fede quello
    backend.state.isolated = true;
    backend.state.clean = true;
    chat.rerender({ currentThreadId: 'thread_1', messages: MESSAGES, isLoading: false });
    await waitFor(() => expect(toggle('Pulita').checked).toBe(true));
    expect(backend.requests.some((r) => r.method === 'GET' && r.path === '/v1/threads/thread_1/modes')).toBe(true);
  });

  it('passando a una conversazione esistente la scelta non la segue, e tornando a una nuova è tutto spento', async () => {
    setupBackend();
    const chat = renderChat();
    fireEvent.click(toggle('Incognito'));
    chat.rerender({ currentThreadId: 't1', messages: MESSAGES });
    await waitFor(() => expect(toggle('Isolata').disabled).toBe(false));
    expect(states().map(([on]) => on)).toEqual([false, false, false]);
    chat.rerender({ currentThreadId: null, messages: [] });
    expect(states()).toEqual([[false, false], [false, false], [false, false]]);
    fireEvent.click(toggle('Isolata'));
    // Aprire un'altra conversazione senza aver inviato: non è la nascita di quella in bozza
    chat.rerender({ currentThreadId: 't2', messages: MESSAGES });
    expect(toggle('Isolata').checked).toBe(false);
    await waitFor(() => expect(toggle('Isolata').disabled).toBe(false));
    expect(toggle('Isolata').checked).toBe(false);
  });
});

describe('Memoria della chat: «Migliora»', () => {
  const improve = async (props: Partial<React.ComponentProps<typeof Chat>>, before: () => void) => {
    const { requests } = mockBackend({
      'GET /v1/models': () => jsonResponse(MODELS),
      'POST /v1/brief': () => jsonResponse({ prompt: 'meglio', question: null }),
    });
    renderChat(props);
    before();
    fireEvent.change(screen.getByRole('textbox', { name: 'Messaggio' }), { target: { value: 'testo' } });
    fireEvent.click(screen.getByRole('button', { name: 'Migliora la richiesta' }));
    await waitFor(() => expect(requests.some((r) => r.path === '/v1/brief')).toBe(true));
    return requests.find((r) => r.path === '/v1/brief')!.body;
  };

  it('in una conversazione nuova con Pulita dice clean', async () => {
    expect((await improve({}, () => fireEvent.click(toggle('Pulita')))).clean).toBe(true);
  });

  it('senza Pulita non lo dice', async () => {
    expect(await improve({}, () => {})).not.toHaveProperty('clean');
  });
});

describe('Memoria della chat: conversazione salvata', () => {
  it('legge le modalità dalla conversazione e Incognito è fermo, con il motivo', async () => {
    await savedChat({ clean: true });
    expect(states()).toEqual([[false, false], [true, false], [false, true]]);
    expect(screen.getByRole('dialog', { name: "Opzioni dell'invio" }).textContent).toContain('Si sceglie solo in una conversazione nuova, prima del primo messaggio.');
    expect(banner()).toBe('Pulita: risponde senza profilo, ricordi e altre chat.');
  });

  it('finché non sono lette gli interruttori restano fermi', async () => {
    mockBackend({});
    renderChat({ currentThreadId: 't1', messages: MESSAGES });
    expect(toggle('Isolata').disabled).toBe(true);
    expect(toggle('Pulita').disabled).toBe(true);
  });

  it('Pulita si cambia subito con PATCH, e il messaggio dopo la porta con sé', async () => {
    const { requests, onThreadModesSaved, onSendMessage } = await savedChat();
    fireEvent.click(toggle('Pulita'));
    expect(toggle('Pulita').checked).toBe(true);
    await waitFor(() => expect(onThreadModesSaved).toHaveBeenCalled());
    expect(patches(requests)).toEqual([{ clean: true }]);
    send('domanda');
    expect(onSendMessage.mock.calls[0][1]).toMatchObject({ clean: true });
    expect(onSendMessage.mock.calls[0][1]).not.toHaveProperty('isolated');
  });

  it('se il PATCH fallisce torna com\'era e lo dice', async () => {
    const { onThreadModesSaved } = await savedChat({ patchFails: true });
    fireEvent.click(toggle('Pulita'));
    expect(toggle('Pulita').checked).toBe(true);
    await screen.findByText('Modalità non salvata: disco pieno');
    expect(toggle('Pulita').checked).toBe(false);
    expect(onThreadModesSaved).not.toHaveBeenCalled();
  });

  it('Isolata senza niente in memoria si accende senza domande', async () => {
    const { requests } = await savedChat();
    fireEvent.click(toggle('Isolata'));
    await waitFor(() => expect(patches(requests)).toEqual([{ isolated: true }]));
    expect(screen.queryByRole('alertdialog')).toBeNull();
  });

  it.each([
    ['Dimenticali', [{ isolated: true, forget: true }], true],
    ['Tienili', [{ isolated: true }], true],
    ['Annulla', [], false],
  ])('Isolata con elementi in memoria chiede: %s', async (choice, sent, on) => {
    const { requests } = await savedChat({ remembered: 3 });
    fireEvent.click(toggle('Isolata'));
    await waitFor(() => expect(confirmDialog().textContent).toContain('In memoria ci sono 3 elementi presi da questa chat'));
    expect(within(confirmDialog()).getAllByRole('button').map((b) => b.textContent)).toEqual(['Annulla', 'Tienili', 'Dimenticali']);
    expect(patches(requests)).toEqual([]);
    answer(choice);
    expect(screen.queryByRole('alertdialog')).toBeNull();
    await waitFor(() => expect(patches(requests)).toEqual(sent));
    expect(toggle('Isolata').checked).toBe(on);
    if (choice === 'Dimenticali') await screen.findByText('Elementi dimenticati: 3.');
  });

  it.each([
    ['Rendi normale', [{ isolated: false }], false],
    ['Annulla', [], true],
  ])('spegnere Isolata chiede conferma: %s', async (choice, sent, on) => {
    const { requests } = await savedChat({ isolated: true });
    fireEvent.click(toggle('Isolata'));
    expect(confirmDialog().textContent).toContain('La memoria potrà leggere anche i messaggi già scritti');
    expect(within(confirmDialog()).getAllByRole('button').map((b) => b.textContent)).toEqual(['Annulla', 'Rendi normale']);
    answer(choice);
    await waitFor(() => expect(patches(requests)).toEqual(sent));
    expect(toggle('Isolata').checked).toBe(on);
  });

  it('la conferma sta nel pannello aperto: Esc e il clic la chiudono senza chiudere le opzioni, e il focus torna all\'interruttore', async () => {
    await savedChat({ isolated: true });
    toggle('Isolata').focus();
    fireEvent.click(toggle('Isolata'));
    fireEvent.mouseDown(confirmDialog());
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByRole('alertdialog')).toBeNull();
    expect(screen.getByRole('dialog', { name: "Opzioni dell'invio" })).toBeTruthy();
    expect(document.activeElement).toBe(toggle('Isolata'));
  });

  it('in una conversazione in incognito è tutto fermo, con il motivo', () => {
    const { requests } = setupBackend();
    renderChat({ currentThreadId: 'thread_1', messages: MESSAGES, incognitoThread: true });
    expect(states()).toEqual([[true, true], [true, true], [true, true]]);
    expect(screen.getByRole('dialog', { name: "Opzioni dell'invio" }).textContent).toContain('Per uscire, apri una nuova conversazione.');
    expect(requests.some((r) => r.path.includes('/modes') || r.path.includes('/context'))).toBe(false);
  });

  it('in incognito il livello dei dati non si salva sul backend', async () => {
    const { requests } = setupBackend();
    renderChat({ currentThreadId: 'thread_1', messages: MESSAGES, incognitoThread: true });
    openOptions();
    fireEvent.click(screen.getByRole('button', { name: 'Interni' }));
    await waitFor(() => expect(chips()).toContain('Dati interni'));
    expect(requests.some((r) => r.path.endsWith('/sensitivity'))).toBe(false);
  });
});
