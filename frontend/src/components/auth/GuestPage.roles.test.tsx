// La pagina di un utente con un ruolo (docs/users/U4_ROLES_CONTRACT.md, 4 e 5): la riga in alto, i limiti, le
// conversazioni salvate e «Le tue richieste».
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { GuestChat, GuestRequest, GuestStatus } from '../../api/guest';
import { jsonResponse, mockBackend, openSseResponse, sseResponse, type RecordedRequest } from '../../test/backend';
import { ThemeProvider } from '../../theme/ThemeContext';
import { GuestPage } from './GuestPage';

const STATUS: GuestStatus = {
  name: 'bea', assistant_name: 'Marvino', turns_left: 30, turns_per_day: 30, expires_at: null, busy: false,
  role_label: 'Famiglia', max_input_chars: 500, keep_days: 30,
  tools: [
    { title: 'Ricerca web', access: 'free' },
    { title: 'Luci', access: 'free' },
    { title: 'Scarica un film', access: 'ask' },
  ],
};
const AT = new Date(Date.now() - 3 * 60_000).toISOString();
const saved = (id: string, title: string): GuestChat => ({ id, title, updated_at: AT });
const asked = (over: Partial<GuestRequest>): GuestRequest => ({ id: 'q1', question: 'Scaricare il film?', status: 'pending', outcome: null, created_at: AT, ...over });

beforeEach(() => {
  Element.prototype.scrollIntoView = vi.fn();
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

type Routes = Parameters<typeof mockBackend>[0];

interface Options {
  status?: Partial<GuestStatus>;
  chats?: GuestChat[];
  requests?: GuestRequest[];
  routes?: Routes;
}

const answer = (text: string, chat?: string) => () =>
  sseResponse([...(chat ? [{ type: 'chat', id: chat }] : []), { type: 'content', delta: text }, { type: 'final', response: { response: text } }, '[DONE]']);

async function setup({ status, chats = [saved('c1', 'La cena'), saved('c2', 'Il treno')], requests = [], routes }: Options = {}) {
  const data = { status: { ...STATUS, ...status }, chats, requests };
  const backend = mockBackend({
    'GET /v1/guest': () => jsonResponse(data.status),
    'GET /v1/guest/requests': () => jsonResponse({ requests: data.requests }),
    'GET /v1/guest/chats': () => jsonResponse({ chats: data.chats }),
    'GET /v1/guest/chats/c1': () =>
      jsonResponse({ id: 'c1', title: 'La cena', messages: [{ from: 'user', text: 'Cosa cucino?', at: AT }, { from: 'assistant', text: 'Una **zuppa**.', at: AT }] }),
    'DELETE /v1/guest/chats/c1': () => {
      data.chats = data.chats.filter((c) => c.id !== 'c1');
      return new Response(null, { status: 204 });
    },
    'DELETE /v1/guest/chat': () => new Response(null, { status: 204 }),
    'POST /v1/guest/stop': () => new Response(null, { status: 204 }),
    'POST /v1/guest/message': answer('Fatto.'),
    ...routes,
  });
  render(
    <ThemeProvider>
      <GuestPage />
    </ThemeProvider>,
  );
  await screen.findByRole('heading', { name: 'Marvino' });
  const sent = (method: string, path: string) => backend.requests.filter((r) => r.method === method && r.path === path);
  return { ...backend, data, sent };
}

const field = () => screen.getByLabelText('Messaggio') as HTMLTextAreaElement;
const write = (text: string) => fireEvent.change(field(), { target: { value: text } });
const press = () => fireEvent.keyDown(field(), { key: 'Enter' });
const send = (text: string) => {
  write(text);
  press();
};
const log = () => within(screen.getByRole('log'));
const bodies = (requests: RecordedRequest[]) => requests.map((r) => r.body);
const openChat = async (title: string) => fireEvent.click(await screen.findByRole('button', { name: new RegExp(`^${title}`) }));

describe('la riga in alto e i limiti', () => {
  it('dice il ruolo, cosa fa da solo, cosa chiede e per quanto si tengono le conversazioni', async () => {
    await setup();
    expect(
      screen.getByText(
        "Accesso «Famiglia». Può usare: Ricerca web, Luci. Con il permesso dell'amministratore: Scarica un film. Le conversazioni si tengono per 30 giorni.",
      ),
    ).toBeTruthy();
  });

  it('senza strumenti e senza salvare, e con un giorno solo', async () => {
    await setup({ status: { tools: [], keep_days: 0 } });
    expect(screen.getByText('Accesso «Famiglia». Può solo conversare. La conversazione non si salva e si cancella quando esci.')).toBeTruthy();
    cleanup();
    await setup({ status: { keep_days: 1 } });
    expect(screen.getByText(/Le conversazioni si tengono per 1 giorno\./)).toBeTruthy();
  });

  it('con molti strumenti ne mostra quattro, e gli altri a richiesta', async () => {
    await setup({ status: { tools: Array.from({ length: 6 }, (_, i) => ({ title: `Cosa ${i + 1}`, access: 'free' as const })) } });
    expect(screen.getByText(/Può usare: Cosa 1, Cosa 2, Cosa 3, Cosa 4 e altri 2\./)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Mostra tutto' }));
    expect(screen.getByText(/Cosa 4, Cosa 5, Cosa 6\./)).toBeTruthy();
  });

  it('il campo si ferma alla lunghezza del ruolo', async () => {
    await setup();
    expect(field().maxLength).toBe(500);
  });

  it('il passo dice lo strumento con il suo nome; la ricerca resta «Cerco sul web...»', async () => {
    let stream!: ReturnType<typeof openSseResponse>;
    await setup({ routes: { 'POST /v1/guest/message': () => (stream = openSseResponse([{ type: 'step', tool: 'casa__accendi', title: 'Accendi' }])) } });
    send('accendi');
    await screen.findByText('Uso: Accendi...');
    await act(async () => stream.push([{ type: 'step', tool: 'web_search', title: 'Ricerca web' }]));
    await screen.findByText('Cerco sul web...');
  });
});

describe('un ruolo che non conserva', () => {
  it('delle route nuove chiama solo quella delle richieste, e non nomina nessuna conversazione', async () => {
    const { requests, sent } = await setup({ status: { keep_days: 0 }, requests: [asked({})] });
    send('Ciao');
    await log().findByText('Fatto.');
    await waitFor(() => expect(sent('GET', '/v1/guest/requests')).toHaveLength(2));
    fireEvent.click(screen.getByRole('button', { name: 'Nuova conversazione' }));
    await waitFor(() => expect(log().queryByText('Fatto.')).toBeNull());
    expect(screen.queryByRole('navigation', { name: 'Conversazioni salvate' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Conversazioni salvate' })).toBeNull();
    expect(requests.filter((r) => r.path.startsWith('/v1/guest/chats'))).toEqual([]);
    expect(bodies(sent('POST', '/v1/guest/message'))).toEqual([{ text: 'Ciao', keep: 0 }]);
  });
});

describe('le conversazioni salvate', () => {
  it('una pagina appena caricata le elenca e parte da una vuota', async () => {
    const { sent } = await setup();
    await screen.findByRole('button', { name: /^La cena/ });
    expect(screen.getByRole('button', { name: /^Il treno/ })).toBeTruthy();
    expect(screen.getByRole('log').textContent).toBe('');
    expect(sent('GET', '/v1/guest/chats/c1')).toEqual([]);
    send('Ciao');
    await log().findByText('Fatto.');
    expect(bodies(sent('POST', '/v1/guest/message'))).toEqual([{ text: 'Ciao', keep: 0, chat: null }]);
  });

  it('quella nuova prende l\'id dal primo evento, e i turni dopo la continuano; l\'elenco si rilegge', async () => {
    const { sent, data } = await setup({ chats: [], routes: { 'POST /v1/guest/message': answer('Fatto.', 'c9') } });
    await screen.findByText("Non c'è ancora nessuna conversazione salvata.");
    data.chats = [saved('c9', 'Ciao')];
    send('Ciao');
    const item = await screen.findByRole('button', { name: /^Ciao/ });
    await waitFor(() => expect(item.getAttribute('aria-current')).toBe('true'));
    send('Ancora');
    await waitFor(() => expect(sent('POST', '/v1/guest/message')).toHaveLength(2));
    expect(sent('POST', '/v1/guest/message')[1].body).toEqual({ text: 'Ancora', chat: 'c9' });
  });

  it('aperta, si legge e si continua, senza chiedere di dimenticare niente', async () => {
    const { sent } = await setup();
    await openChat('La cena');
    await log().findByText('Cosa cucino?');
    expect(log().getByText('zuppa').tagName).toBe('STRONG');
    send('E poi?');
    await log().findByText('Fatto.');
    expect(bodies(sent('POST', '/v1/guest/message'))).toEqual([{ text: 'E poi?', chat: 'c1' }]);
  });

  it('«Nuova conversazione» la lascia dov\'è e ne comincia un\'altra', async () => {
    const { sent } = await setup();
    await openChat('La cena');
    await log().findByText('Cosa cucino?');
    fireEvent.click(screen.getByRole('button', { name: 'Nuova conversazione' }));
    await waitFor(() => expect(log().queryByText('Cosa cucino?')).toBeNull());
    expect(sent('DELETE', '/v1/guest/chats/c1')).toEqual([]);
    send('Ciao');
    await log().findByText('Fatto.');
    expect(bodies(sent('POST', '/v1/guest/message'))).toEqual([{ text: 'Ciao', keep: 0, chat: null }]);
  });

  it('una risposta arrivata dopo che si è cominciata un\'altra non la riporta a video', async () => {
    let release!: (res: Response) => void;
    await setup({ routes: { 'GET /v1/guest/chats/c1': () => new Promise<Response>((resolve) => (release = resolve)) } });
    await openChat('La cena');
    await screen.findByText('Apro la conversazione...');
    write('presto');
    expect((screen.getByRole('button', { name: 'Invia' }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole('button', { name: 'Nuova conversazione' }));
    await waitFor(() => expect(screen.queryByText('Apro la conversazione...')).toBeNull());
    await act(async () => release(jsonResponse({ id: 'c1', title: 'La cena', messages: [{ from: 'user', text: 'Cosa cucino?', at: AT }] })));
    expect(log().queryByText('Cosa cucino?')).toBeNull();
  });

  it('mentre un turno lavora non se ne apre né se ne elimina un\'altra; lasciata a metà, il suo id in ritardo non vale', async () => {
    let stream!: ReturnType<typeof openSseResponse>;
    let calls = 0;
    const { sent } = await setup({
      routes: { 'POST /v1/guest/message': () => (calls++ ? answer('Seconda.')() : (stream = openSseResponse([]))) },
    });
    await screen.findByRole('button', { name: /^La cena/ });
    send('lunga');
    await screen.findByRole('button', { name: 'Ferma' });
    expect((screen.getByRole('button', { name: /^La cena/ }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole('button', { name: 'Elimina la conversazione «La cena»' }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole('button', { name: 'Nuova conversazione' }));
    // La pagina è già vuota quando arriva ciò che era in viaggio: niente lo può più coprire
    await waitFor(() => expect(log().queryByText('lunga')).toBeNull());
    // Ciò che era già in viaggio arriva dopo l'abbandono
    await act(async () => {
      stream.push([{ type: 'chat', id: 'c7' }]);
      stream.end();
    });
    await screen.findByRole('button', { name: 'Invia' });
    send('breve');
    await log().findByText('Seconda.');
    expect(sent('POST', '/v1/guest/message')[1].body).toEqual({ text: 'breve', keep: 0, chat: null });
  });

  it('si elimina solo dopo la conferma; eliminata quella aperta si torna a una vuota', async () => {
    const { sent } = await setup();
    await openChat('La cena');
    await log().findByText('Cosa cucino?');
    fireEvent.click(screen.getByRole('button', { name: 'Elimina la conversazione «La cena»' }));
    fireEvent.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Annulla' }));
    expect(sent('DELETE', '/v1/guest/chats/c1')).toEqual([]);
    fireEvent.click(screen.getByRole('button', { name: 'Elimina la conversazione «La cena»' }));
    fireEvent.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Elimina' }));
    await waitFor(() => expect(screen.queryByRole('button', { name: /^La cena/ })).toBeNull());
    expect(sent('DELETE', '/v1/guest/chats/c1')).toHaveLength(1);
    expect(log().queryByText('Cosa cucino?')).toBeNull();
    send('Ciao');
    await log().findByText('Fatto.');
    expect(sent('POST', '/v1/guest/message')[0].body).toEqual({ text: 'Ciao', keep: 0, chat: null });
  });

  it('quella sparita altrove: il testo resta nel campo e il prossimo invio ne comincia una', async () => {
    let calls = 0;
    const { sent } = await setup({
      routes: {
        'POST /v1/guest/message': () => (calls++ ? answer('Fatto.')() : jsonResponse({ detail: { code: 'not_found', message: 'no' } }, 404)),
      },
    });
    await openChat('La cena');
    await log().findByText('Cosa cucino?');
    send('E poi?');
    await screen.findByText(/Quella conversazione non c'è più/);
    expect(field().value).toBe('E poi?');
    expect(log().queryByText('Cosa cucino?')).toBeNull();
    press();
    await log().findByText('Fatto.');
    expect(sent('POST', '/v1/guest/message')[1].body).toEqual({ text: 'E poi?', keep: 0, chat: null });
  });

  const gone = () => jsonResponse({ detail: { code: 'not_found' } }, 404);

  it('aprirne una sparita altrove lo dice e rilegge l\'elenco', async () => {
    const { data, sent } = await setup({ routes: { 'GET /v1/guest/chats/c1': gone } });
    const item = await screen.findByRole('button', { name: /^La cena/ });
    data.chats = [saved('c2', 'Il treno')];
    fireEvent.click(item);
    await screen.findByText("Quella conversazione non c'è più.");
    await waitFor(() => expect(screen.queryByRole('button', { name: /^La cena/ })).toBeNull());
    expect(sent('GET', '/v1/guest/chats')).toHaveLength(2);
  });

  it('eliminarne una già eliminata altrove non è un errore', async () => {
    const { data } = await setup({ routes: { 'DELETE /v1/guest/chats/c1': gone } });
    await openChat('La cena');
    await log().findByText('Cosa cucino?');
    data.chats = [saved('c2', 'Il treno')];
    fireEvent.click(screen.getByRole('button', { name: 'Elimina la conversazione «La cena»' }));
    fireEvent.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Elimina' }));
    await waitFor(() => expect(screen.queryByRole('button', { name: /^La cena/ })).toBeNull());
    expect(log().queryByText('Cosa cucino?')).toBeNull();
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('sul telefono stanno in un cassetto: si apre dal pulsante, si chiude con Esc o scegliendone una', async () => {
    vi.stubGlobal('matchMedia', (query: string) => ({ matches: false, media: query, addEventListener: () => {}, removeEventListener: () => {} }));
    await setup();
    const opener = await screen.findByRole('button', { name: 'Conversazioni salvate' });
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(screen.queryByRole('button', { name: /^La cena/ })).toBeNull();

    opener.focus();
    fireEvent.click(opener);
    const drawer = screen.getByRole('dialog', { name: 'Conversazioni salvate' });
    expect(drawer.contains(document.activeElement)).toBe(true);
    fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(document.activeElement).toBe(opener);

    fireEvent.click(opener);
    await openChat('La cena');
    expect(screen.queryByRole('dialog')).toBeNull();
    await log().findByText('Cosa cucino?');
  });
});

describe('le tue richieste', () => {
  it('senza richieste non c\'è niente', async () => {
    const { sent } = await setup();
    await waitFor(() => expect(sent('GET', '/v1/guest/requests')).toHaveLength(1));
    expect(screen.queryByRole('region', { name: 'Le tue richieste' })).toBeNull();
  });

  it('mostra stato ed esito come testo, e si possono chiudere', async () => {
    await setup({
      requests: [asked({}), asked({ id: 'q2', question: '**Spegnere** <b>tutto</b>?', status: 'denied', outcome: 'Rifiutata dall\'amministratore.' })],
    });
    const section = within(await screen.findByRole('region', { name: 'Le tue richieste' }));
    expect(section.getAllByRole('listitem').map((li) => li.textContent)).toEqual([
      'Scaricare il film?In attesa · 3 minuti fa',
      "**Spegnere** <b>tutto</b>?Rifiutata — Rifiutata dall'amministratore. · 3 minuti fa",
    ]);
    expect(section.getAllByRole('listitem')[1].querySelector('b')).toBeNull();
    fireEvent.click(section.getByRole('button', { name: 'Le tue richieste (2)' }));
    expect(section.queryByRole('listitem')).toBeNull();
  });

  it('si rileggono dopo ogni turno e al ritorno sulla pagina', async () => {
    const { data, sent } = await setup();
    await waitFor(() => expect(sent('GET', '/v1/guest/requests')).toHaveLength(1));
    data.requests = [asked({})];
    send('scarica');
    await screen.findByText('Scaricare il film?');
    data.requests = [asked({ status: 'done', outcome: 'Fatto.' })];
    await act(async () => void window.dispatchEvent(new Event('focus')));
    const section = within(screen.getByRole('region', { name: 'Le tue richieste' }));
    await section.findByText('Fatta');
  });
});
