// «Proposte»: si accetta una per volta, lo «scarta» si può annullare, e le date partono come sono scritte.
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Proposal, ProposalResult } from '../../api/perception';
import { jsonResponse, mockBackend } from '../../test/backend';
import { proposal } from '../../test/perception';
import { expiryText, proposalDate, repeatedText } from './proposalText';
import { ProposalsView } from './ProposalsView';
import { PAGE_SIZE, UNDO_MS } from './useProposalList';
import '../settings/SettingsModal';

interface Options {
  list?: Proposal[];
  accept?: (body: any, current: Proposal) => Response | Promise<Response>;
  dismiss?: () => Response;
  enabled?: boolean;
  sources?: unknown[];
  devices?: unknown[];
}

const accepted = (current: Proposal, result: ProposalResult, already = false) =>
  jsonResponse({ proposal: { ...current, status: 'accepted', result, decided_at: '2026-12-21T09:00:00+00:00' }, already });

const fail = (status: number, code: string, message: string) => () => jsonResponse({ detail: { code, message } }, status);

function setup({ list = [proposal()], accept, dismiss, enabled = true, sources = [], devices = [] }: Options = {}) {
  const onOpenConversation = vi.fn();
  const byId = (path: string) => list.find((p) => p.id === path.split('/')[3])!;
  const backend = mockBackend(
    {
      'GET /v1/proposals': (req) => {
        const params = new URLSearchParams(req.search);
        const status = params.get('status');
        const found = status ? list.filter((p) => p.status === status) : list;
        const offset = Number(params.get('offset') ?? 0);
        return jsonResponse({ proposals: found.slice(offset, offset + Number(params.get('limit'))), total: found.length });
      },
      'GET /v1/devices': () => jsonResponse(devices),
      'GET /v1/perception/status': () => jsonResponse({ enabled, counts: {}, today: {}, waiting: {}, last_error: null }),
      'GET /v1/perception/sources': () => jsonResponse({ sources }),
      'GET /v1/settings/perception': () =>
        jsonResponse({
          enabled: { value: enabled, source: 'default' },
          retention_days: { value: 7, source: 'default' },
          alerts_per_day: { value: 3, source: 'default' },
          quiet_hours: { value: '', source: 'default' },
        }),
    },
    [
      [/\/accept$/, (req) => (accept ?? ((_body, current) => accepted(current, { kind: 'acknowledged' })))(req.body, byId(req.path))],
      [/\/dismiss$/, (req) => (dismiss ?? (() => jsonResponse({ proposal: { ...byId(req.path), status: 'dismissed' } })))()],
    ],
  );
  const view = render(<ProposalsView onOpenConversation={onOpenConversation} />);
  const posts = () => backend.requests.filter((r) => r.method === 'POST');
  const reads = () => backend.requests.filter((r) => r.method === 'GET' && r.path === '/v1/proposals');
  return { ...backend, ...view, posts, reads, onOpenConversation };
}

const card = async (id = 'prp_1') => within(await screen.findByTestId(`proposal-${id}`));
const button = (scope: ReturnType<typeof within>, name: string) => scope.getByRole('button', { name }) as HTMLButtonElement;
const type = (scope: ReturnType<typeof within>, label: string, value: string) =>
  fireEvent.change(scope.getByLabelText(label), { target: { value } });

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllEnvs();
  window.history.replaceState(null, '', '/');
});

describe('accettare', () => {
  it.each([
    ['task', 'Da fare', "Parlane con l'assistente", { kind: 'conversation', thread_id: 'thread_perception_prp_1' }, 'Apri la conversazione', '/c/thread_perception_prp_1'],
    ['question', 'Domanda', "Parlane con l'assistente", { kind: 'conversation', thread_id: 'thread_perception_prp_1' }, 'Apri la conversazione', '/c/thread_perception_prp_1'],
    ['calendar_event', 'Appuntamento', 'Metti in calendario', { kind: 'calendar_event', uid: 'evt@esempio.invalid' }, "Apri l'evento", '/calendario?evento=evt%40esempio.invalid'],
    ['memory', 'Da ricordare', 'Ricorda', { kind: 'memory', fact_id: 7, created: true }, 'Apri la memoria', '/memoria'],
  ] as const)('%s: il pulsante dice cosa succede, il corpo è vuoto e c\'è il link', async (kind, label, action, result, linkName, href) => {
    const { posts } = setup({
      list: [proposal({ type: kind, date: kind === 'calendar_event' ? '2026-12-31' : '' })],
      accept: (_body, current) => accepted(current, result),
    });
    const scope = await card();
    expect(scope.getByText(label)).toBeTruthy();
    fireEvent.click(button(scope, action));
    const link = await scope.findByRole('link', { name: linkName });
    expect(link.getAttribute('href')).toBe(href);
    expect(posts()).toHaveLength(1);
    expect(posts()[0].path).toBe('/v1/proposals/prp_1/accept');
    expect(posts()[0].body).toEqual({});
    expect(scope.queryByRole('button', { name: 'Scarta' })).toBeNull();
  });

  it('un avviso: se ne prende atto, senza link', async () => {
    const { posts } = setup({ list: [proposal({ type: 'alert', interrupt: true })] });
    const scope = await card();
    expect(scope.getByText('Richiede attenzione')).toBeTruthy();
    fireEvent.click(button(scope, 'Ho visto'));
    expect(await scope.findByText('Visto.')).toBeTruthy();
    expect(scope.queryByRole('link')).toBeNull();
    expect(posts()[0].body).toEqual({});
  });

  it('un tipo che non si conosce ha un nome neutro e funziona', async () => {
    const { posts } = setup({ list: [proposal({ type: 'ricetta' })] });
    const scope = await card();
    expect(scope.getByText('Proposta')).toBeTruthy();
    fireEvent.click(button(scope, 'Accetta'));
    await scope.findByText('Visto.');
    expect(posts()).toHaveLength(1);
  });

  it('il link della conversazione la apre passando da chi conosce l\'elenco', async () => {
    const { onOpenConversation } = setup({ accept: (_b, current) => accepted(current, { kind: 'conversation', thread_id: 'thread_x' }) });
    const scope = await card();
    fireEvent.click(button(scope, "Parlane con l'assistente"));
    fireEvent.click(await scope.findByRole('link', { name: 'Apri la conversazione' }));
    expect(onOpenConversation).toHaveBeenCalledWith('thread_x');
  });

  it('partono solo i campi cambiati', async () => {
    const { posts } = setup({ list: [proposal({ date: '2026-12-31T18:00' })] });
    const scope = await card();
    fireEvent.click(button(scope, 'Modifica'));
    type(scope, 'Titolo', '  Comprare il pane integrale ');
    fireEvent.click(button(scope, "Parlane con l'assistente"));
    await scope.findByText('Visto.');
    expect(posts()[0].body).toEqual({ title: 'Comprare il pane integrale' });
    // Il modulo si chiude: la scheda torna a dire di cosa si tratta
    expect(scope.getByRole('heading', { name: 'Comprare il pane' })).toBeTruthy();
  });

  it('dettagli svuotati e ora tolta partono', async () => {
    const { posts } = setup({ list: [proposal({ date: '2026-12-31T18:00' })] });
    const scope = await card();
    fireEvent.click(button(scope, 'Modifica'));
    type(scope, 'Dettagli', '');
    type(scope, 'Ora (facoltativa)', '');
    fireEvent.click(button(scope, "Parlane con l'assistente"));
    await scope.findByText('Visto.');
    expect(posts()[0].body).toEqual({ details: '', date: '2026-12-31' });
  });

  it('annullare le modifiche non le manda, e un titolo vuoto blocca', async () => {
    const { posts } = setup();
    const scope = await card();
    fireEvent.click(button(scope, 'Modifica'));
    type(scope, 'Titolo', '   ');
    expect(button(scope, "Parlane con l'assistente").disabled).toBe(true);
    fireEvent.click(button(scope, 'Annulla le modifiche'));
    fireEvent.click(button(scope, "Parlane con l'assistente"));
    await scope.findByText('Visto.');
    expect(posts()[0].body).toEqual({});
  });

  it('rileggendo una proposta arricchita, ciò che non si è scritto non la riscrive', async () => {
    const list = [proposal()];
    const { posts, reads } = setup({ list });
    const scope = await card();
    fireEvent.click(button(scope, 'Modifica'));
    type(scope, 'Titolo', 'Pane di segale');
    // Un doppione si è unito a lei e ha portato data e dettagli
    list[0] = proposal({ date: '2027-01-02', details: 'Per domenica' });
    fireEvent.click(screen.getByRole('button', { name: 'Aggiorna le proposte' }));
    await waitFor(() => expect(reads()).toHaveLength(2));
    await waitFor(() => expect((scope.getByLabelText('Giorno') as HTMLInputElement).value).toBe('2027-01-02'));
    fireEvent.click(button(scope, "Parlane con l'assistente"));
    await scope.findByText('Visto.');
    expect(posts()[0].body).toEqual({ title: 'Pane di segale' });
  });

  // Con un fuso diverso da Roma un giro da Date e toISOString sposterebbe giorno e ora
  it.each([
    ['', '2026-12-31'],
    ['00:30', '2026-12-31T00:30'],
  ])('un appuntamento senza data aspetta il giorno; con ora «%s» parte %s', async (time, sent) => {
    vi.stubEnv('TZ', 'Pacific/Auckland');
    expect(new Date(2026, 11, 31).getTimezoneOffset()).toBeLessThan(-600);
    const { posts } = setup({ list: [proposal({ type: 'calendar_event', date_said: "l'ultimo dell'anno" })] });
    const scope = await card();
    // La data è già aperta, senza premere «Modifica»
    expect(scope.getByLabelText('Giorno')).toBeTruthy();
    expect(scope.queryByLabelText('Titolo')).toBeNull();
    expect(scope.getByText("Data detta: l'ultimo dell'anno")).toBeTruthy();
    expect(button(scope, 'Metti in calendario').disabled).toBe(true);
    fireEvent.click(button(scope, 'Metti in calendario'));
    expect(posts()).toHaveLength(0);

    type(scope, 'Giorno', '2026-12-31');
    type(scope, 'Ora (facoltativa)', time);
    expect(button(scope, 'Metti in calendario').disabled).toBe(false);
    fireEvent.click(button(scope, 'Metti in calendario'));
    await waitFor(() => expect(posts()).toHaveLength(1));
    expect(posts()[0].body).toEqual({ date: sent });
  });

  it('una data già accettata si scrive com\'è anche con un altro fuso', () => {
    vi.stubEnv('TZ', 'Pacific/Auckland');
    expect(proposalDate('2026-12-31T00:30')).toBe('giovedì 31 dicembre 2026 alle 00:30');
    expect(proposalDate('2026-12-31')).toBe('giovedì 31 dicembre 2026');
  });

  it('già accettata altrove: si vede il risultato, non un errore', async () => {
    setup({ accept: (_b, current) => accepted(current, { kind: 'memory', fact_id: 1, created: false }, true) });
    const scope = await card();
    fireEvent.click(button(scope, "Parlane con l'assistente"));
    expect(await scope.findByText('Era già stata accettata.')).toBeTruthy();
    expect(scope.getByText('Era già in memoria.')).toBeTruthy();
    expect(scope.queryByRole('alert')).toBeNull();
  });

  it('mentre il server la sta ancora accettando lo dice e fa rileggere', async () => {
    setup({ accept: (_b, current) => jsonResponse({ proposal: { ...current, status: 'accepting' }, already: true }) });
    const scope = await card();
    fireEvent.click(button(scope, "Parlane con l'assistente"));
    expect(await scope.findByText('La sto ancora accettando.')).toBeTruthy();
    expect(button(scope, "Aggiorna l'elenco")).toBeTruthy();
  });

  it('manca la data: il messaggio del server e il campo del giorno', async () => {
    setup({ accept: fail(422, 'date_required', 'Manca la data: aggiungila prima di accettare.') });
    const scope = await card();
    expect(scope.queryByLabelText('Giorno')).toBeNull();
    fireEvent.click(button(scope, "Parlane con l'assistente"));
    expect((await scope.findByRole('alert')).textContent).toBe('Manca la data: aggiungila prima di accettare.');
    expect(scope.getByLabelText('Giorno')).toBeTruthy();
    expect(button(scope, 'Scarta').disabled).toBe(false);
  });

  it('azione non riuscita: il messaggio, e la scheda resta usabile', async () => {
    const { posts } = setup({ accept: fail(502, 'action_failed', "L'azione non è riuscita: la proposta resta in attesa.") });
    const scope = await card();
    fireEvent.click(button(scope, "Parlane con l'assistente"));
    expect((await scope.findByRole('alert')).textContent).toContain('resta in attesa');
    fireEvent.click(button(scope, "Parlane con l'assistente"));
    await waitFor(() => expect(posts()).toHaveLength(2));
  });

  it.each([
    [409, 'dismissed', 'La proposta è stata scartata.'],
    [409, 'accepted', 'La proposta è già stata accettata.'],
    [404, 'not_found', 'La proposta non esiste.'],
  ])('%i %s: il messaggio, niente più pulsanti, e si rilegge l\'elenco', async (status, code, message) => {
    const { reads } = setup({ accept: fail(status, code, message) });
    const scope = await card();
    fireEvent.click(button(scope, "Parlane con l'assistente"));
    expect((await scope.findByRole('alert')).textContent).toBe(message);
    expect(scope.queryByRole('button', { name: 'Scarta' })).toBeNull();
    const before = reads().length;
    fireEvent.click(button(scope, "Aggiorna l'elenco"));
    await waitFor(() => expect(reads().length).toBe(before + 1));
    await waitFor(() => expect(screen.queryByText(message)).toBeNull());
  });
});

describe('scartare', () => {
  // I timer finti dopo il caricamento: l'attesa di Testing Library ne ha bisogno veri
  async function dismissed(options: Options = {}) {
    const rest = setup(options);
    const scope = await card();
    vi.useFakeTimers();
    fireEvent.click(button(scope, 'Scarta'));
    return rest;
  }
  const wait = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));

  it('la richiesta parte solo quando il tempo per annullare è passato', async () => {
    const { posts } = await dismissed();
    expect(screen.getByText('Scartata: Comprare il pane')).toBeTruthy();
    await wait(UNDO_MS - 1);
    expect(posts()).toHaveLength(0);
    await wait(1);
    expect(posts().map((r) => r.path)).toEqual(['/v1/proposals/prp_1/dismiss']);
    expect(screen.queryByText(/Comprare il pane/)).toBeNull();
  });

  it('«Annulla» non manda niente, nemmeno lasciando la pagina', async () => {
    const { posts, unmount } = await dismissed();
    fireEvent.click(screen.getByRole('button', { name: 'Annulla' }));
    expect(screen.getByRole('button', { name: 'Scarta' })).toBeTruthy();
    await wait(UNDO_MS * 2);
    window.dispatchEvent(new Event('pagehide'));
    unmount();
    expect(posts()).toHaveLength(0);
  });

  it('chiudendo la pagina parte subito, con keepalive, una volta sola', async () => {
    const { posts, unmount, fetchMock } = await dismissed();
    act(() => void window.dispatchEvent(new Event('pagehide')));
    await wait(UNDO_MS * 2);
    unmount();
    await wait(0);
    expect(posts()).toHaveLength(1);
    const sent = fetchMock.mock.calls.find(([url]) => String(url).endsWith('/dismiss'))!;
    expect(sent[1]?.keepalive).toBe(true);
  });

  it('passando a un\'altra vista parte subito, una volta sola', async () => {
    const { posts, unmount } = await dismissed();
    unmount();
    await wait(0);
    expect(posts()).toHaveLength(1);
    await wait(UNDO_MS * 2);
    expect(posts()).toHaveLength(1);
  });

  it('passando a «Decise» non è lasciare la pagina: si può ancora annullare', async () => {
    const { posts } = await dismissed();
    fireEvent.click(screen.getByRole('tab', { name: 'Decise' }));
    await wait(100);
    fireEvent.click(screen.getByRole('tab', { name: 'Da decidere' }));
    await wait(100);
    expect(posts()).toHaveLength(0);
    fireEvent.click(screen.getByRole('button', { name: 'Annulla' }));
    await wait(UNDO_MS * 2);
    expect(posts()).toHaveLength(0);
  });

  it('accettata nel frattempo: il messaggio del server sulla scheda', async () => {
    await dismissed({ dismiss: fail(409, 'accepted', 'La proposta è già stata accettata.') });
    await wait(UNDO_MS);
    expect(screen.getByRole('alert').textContent).toBe('La proposta è già stata accettata.');
    expect(screen.queryByRole('button', { name: 'Scarta' })).toBeNull();
  });

  it('server che non risponde: la proposta torna com\'era', async () => {
    await dismissed({ dismiss: () => jsonResponse({ detail: 'Guasto finto' }, 500) });
    await wait(UNDO_MS);
    expect(screen.getByRole('alert').textContent).toBe('Guasto finto');
    expect(screen.getByRole('button', { name: 'Scarta' })).toBeTruthy();
  });

  it('non c\'è un «scarta tutte», né un «accetta tutte»', async () => {
    setup({ list: [proposal(), proposal({ id: 'prp_2', title: 'Altra' })] });
    await card();
    expect(screen.queryByRole('button', { name: /tutt[ei]/i })).toBeNull();
  });
});

describe('la scheda', () => {
  it('parole, motivo, fonte col nome del dispositivo, ritorni e scadenza', async () => {
    const soon = new Date(Date.now() + 2.5 * 86_400_000).toISOString();
    setup({
      list: [proposal({ source_id: 'dev_1:micro', merged: 2, expires_at: soon })],
      devices: [{ id: 'dev_1', name: 'Altoparlante finto', room: 'Cucina' }],
    });
    const scope = await card();
    await waitFor(() => expect(scope.getByText(/Altoparlante finto \(micro\) · Cucina/)).toBeTruthy());
    expect(scope.getByText('«ricordati il pane»')).toBeTruthy();
    expect(scope.getByText('Perché: Qualcuno lo ha chiesto')).toBeTruthy();
    expect(scope.getByText('Tornata altre 2 volte')).toBeTruthy();
    expect(scope.getByText('Si cancella tra 2 giorni')).toBeTruthy();
  });

  it('parole scadute: non ci sono; scadenza lontana: non si dice', async () => {
    setup({ list: [proposal({ quote: '', expires_at: new Date(Date.now() + 20 * 86_400_000).toISOString() })] });
    const scope = await card();
    expect(scope.queryByText('Parole ascoltate')).toBeNull();
    expect(scope.queryByText(/Si cancella/)).toBeNull();
  });

  it("un'email dice da chi viene e con quale oggetto, e cita le parole dell'email", async () => {
    setup({
      list: [proposal({ source_id: 'mail:email_primary', mail: { from: 'Persona Finta <finta@example.com>', subject: 'Riunione' } })],
    });
    const scope = await card();
    expect(scope.getByText("Da un'email di Persona Finta <finta@example.com>: Riunione")).toBeTruthy();
    expect(scope.getByText("Parole dell'email")).toBeTruthy();
    expect(scope.queryByText('Parole ascoltate')).toBeNull();
    expect(scope.queryByText(/mail:email_primary/)).toBeNull();
  });

  it("un'email di cui non restano mittente e oggetto si dice lo stesso", async () => {
    setup({ list: [proposal({ source_id: 'mail:email_primary', quote: '', mail: { from: '', subject: '' } })] });
    const scope = await card();
    expect(scope.getByText("Da un'email")).toBeTruthy();
    expect(scope.queryByText(/mail:email_primary/)).toBeNull();
  });

  it('la data detta si vede solo se la data manca', async () => {
    setup({ list: [proposal({ date: '2026-12-31', date_said: 'giovedì prossimo' })] });
    const scope = await card();
    expect(scope.getByText('Quando: giovedì 31 dicembre 2026')).toBeTruthy();
    expect(scope.queryByText(/giovedì prossimo/)).toBeNull();
  });

  it('i testi della scadenza e dei ritorni', () => {
    const now = new Date('2026-12-20T12:00:00Z');
    expect(expiryText(null, now)).toBeNull();
    expect(expiryText('2026-12-27T12:00:00Z', now)).toBeNull();
    expect(expiryText('2026-12-27T11:00:00Z', now)).toBe('Si cancella tra 6 giorni');
    expect(expiryText('2026-12-21T13:00:00Z', now)).toBe('Si cancella tra 1 giorno');
    expect(expiryText('2026-12-20T13:00:00Z', now)).toBe('Si cancella entro 24 ore');
    expect(expiryText('2026-12-20T11:00:00Z', now)).toBe('Sta per essere cancellata');
    expect(repeatedText(1)).toBe('Tornata un’altra volta');
  });
});

describe('elenco', () => {
  it('le altre pagine con «Mostra altre», senza doppioni', async () => {
    const list = Array.from({ length: PAGE_SIZE + 3 }, (_, i) => proposal({ id: `prp_${i}`, title: `Cosa ${i}` }));
    const { reads } = setup({ list });
    await card('prp_0');
    expect(screen.getAllByRole('listitem')).toHaveLength(PAGE_SIZE);
    fireEvent.click(screen.getByRole('button', { name: 'Mostra altre' }));
    await card(`prp_${PAGE_SIZE + 2}`);
    expect(screen.getAllByRole('listitem')).toHaveLength(PAGE_SIZE + 3);
    expect(reads().at(-1)!.search).toBe(`?status=pending&limit=${PAGE_SIZE}&offset=${PAGE_SIZE}`);
    expect(screen.queryByRole('button', { name: 'Mostra altre' })).toBeNull();
  });

  it('dopo una decisione la pagina seguente non salta nessuna', async () => {
    const list = Array.from({ length: PAGE_SIZE + 3 }, (_, i) => proposal({ id: `prp_${i}` }));
    const { reads } = setup({ list });
    const scope = await card('prp_0');
    fireEvent.click(button(scope, "Parlane con l'assistente"));
    await scope.findByText('Visto.');
    fireEvent.click(screen.getByRole('button', { name: 'Mostra altre' }));
    await waitFor(() => expect(reads().at(-1)!.search).toContain(`offset=${PAGE_SIZE - 1}`));
  });

  it('«Decise»: accettate e scartate, anche dietro a una pagina di cose in attesa, senza azioni', async () => {
    const list = [
      ...Array.from({ length: PAGE_SIZE }, (_, i) => proposal({ id: `wait_${i}` })),
      proposal({ id: 'yes', status: 'accepted', result: { kind: 'memory', fact_id: 1, created: true } }),
      proposal({ id: 'no', status: 'dismissed', decided_at: '2026-12-21T09:00:00+00:00' }),
    ];
    setup({ list });
    await card('wait_0');
    fireEvent.click(screen.getByRole('tab', { name: 'Decise' }));
    const yes = await card('yes');
    expect(yes.getByRole('link', { name: 'Apri la memoria' })).toBeTruthy();
    expect((await card('no')).getByText(/^Scartata/)).toBeTruthy();
    expect(screen.getAllByRole('listitem')).toHaveLength(2);
    expect(screen.queryByRole('button', { name: 'Scarta' })).toBeNull();
  });

  it('un errore di lettura si può riprovare', async () => {
    let broken = true;
    mockBackend({
      'GET /v1/proposals': () => (broken ? jsonResponse({ detail: 'Guasto finto' }, 500) : jsonResponse({ proposals: [proposal()], total: 1 })),
    });
    render(<ProposalsView onOpenConversation={() => {}} />);
    expect((await screen.findByRole('alert')).textContent).toContain('Guasto finto');
    broken = false;
    fireEvent.click(screen.getByRole('button', { name: 'Riprova' }));
    await card();
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('spenta: lo spiega e apre le impostazioni sulla scheda giusta', async () => {
    setup({ list: [], enabled: false });
    fireEvent.click(await screen.findByRole('button', { name: "Apri le impostazioni dell'ascolto" }));
    const tab = await screen.findByRole('tab', { name: 'Ascolto e sensori' });
    expect(tab.getAttribute('aria-selected')).toBe('true');
  });

  it('accesa ma senza fonti', async () => {
    setup({ list: [] });
    expect(await screen.findByText(/nessun dispositivo o sensore ha ancora mandato qualcosa/)).toBeTruthy();
  });

  it('accesa, con fonti, niente da decidere', async () => {
    setup({ list: [], sources: [{ source_id: 'x' }] });
    expect(await screen.findByText("Non c'è niente da decidere.")).toBeTruthy();
  });
});

describe('appunti e progetti', () => {
  const NOTES = [
    { id: 'note_1', text: 'Imparare a fare il pane' },
    { id: 'note_2', text: 'Comprare la farina buona' },
  ];
  const project = (over: Partial<Proposal> = {}) =>
    proposal({ type: 'project', title: 'Il pane fatto in casa', details: 'Sfornare una pagnotta', quote: '', source_id: 'appunti_interni', notes: NOTES, project: null, ...over });
  const created = (_body: unknown, current: Proposal) => accepted(current, { kind: 'project', slug: 'il-pane' });
  const denied = (canOverride: boolean) =>
    jsonResponse({ detail: { code: 'flow_denied', message: 'Uscita verso il repository dei progetti.', can_override: canOverride } }, 409);
  const dialog = () => within(screen.getByRole('alertdialog'));

  it('un appunto: «Segnalo», senza date, e il risultato porta agli appunti', async () => {
    const { posts } = setup({ list: [proposal({ type: 'note' })], accept: (_b, current) => accepted(current, { kind: 'note' }) });
    const scope = await card();
    expect(scope.getByText('Appunto')).toBeTruthy();
    fireEvent.click(button(scope, 'Modifica'));
    expect(scope.getByLabelText('Titolo')).toBeTruthy();
    expect(scope.queryByLabelText('Giorno')).toBeNull();
    fireEvent.click(button(scope, 'Segnalo'));
    expect(await scope.findByText('Segnato tra gli appunti.')).toBeTruthy();
    expect(scope.getByRole('link', { name: 'Apri gli appunti' }).getAttribute('href')).toBe('/progetti?scheda=appunti');
    expect(posts()[0].body).toEqual({});
  });

  it('un appunto che c’era già lo dice, e un risultato di altra forma porta comunque agli appunti', async () => {
    setup({
      list: [proposal({ type: 'note' }), proposal({ id: 'prp_2', type: 'note' })],
      accept: (_b, current) => accepted(current, current.id === 'prp_1' ? { kind: 'note', created: false } : { kind: 'acknowledged' }),
    });
    for (const [id, text] of [['prp_1', 'Era già tra gli appunti.'], ['prp_2', 'Segnato tra gli appunti.']]) {
      const scope = await card(id);
      fireEvent.click(button(scope, 'Segnalo'));
      expect(await scope.findByText(text)).toBeTruthy();
      expect(scope.getByRole('link', { name: 'Apri gli appunti' })).toBeTruthy();
    }
  });

  it('un progetto nuovo: gli appunti da cui nasce, niente citazione né fonte, «Crea il progetto»', async () => {
    const { posts } = setup({ list: [project()], accept: created });
    const scope = await card();
    expect(scope.getByText('Progetto')).toBeTruthy();
    expect(within(scope.getByRole('list', { name: 'Dagli appunti' })).getAllByRole('listitem').map((li) => li.textContent)).toEqual(NOTES.map((n) => n.text));
    expect(scope.queryByText('Parole ascoltate')).toBeNull();
    expect(scope.queryByText(/appunti_interni/)).toBeNull();
    fireEvent.click(button(scope, 'Crea il progetto'));
    expect(await scope.findByText('Progetto creato.')).toBeTruthy();
    expect(scope.getByRole('link', { name: 'Apri il progetto' }).getAttribute('href')).toBe('/progetti/il-pane');
    expect(posts()[0].body).toEqual({});
  });

  it('«Modifica» corregge titolo e obiettivo, e parte solo ciò che è cambiato', async () => {
    const { posts } = setup({ list: [project()], accept: created });
    const scope = await card();
    fireEvent.click(button(scope, 'Modifica'));
    expect(scope.queryByLabelText('Giorno')).toBeNull();
    expect(scope.queryByLabelText('Dettagli')).toBeNull();
    type(scope, 'Obiettivo', 'Una pagnotta a settimana');
    fireEvent.click(button(scope, 'Crea il progetto'));
    await scope.findByText('Progetto creato.');
    expect(posts()[0].body).toEqual({ details: 'Una pagnotta a settimana' });
  });

  it('un’aggiunta: «Aggiungi a <titolo>», niente «Modifica»', async () => {
    const { posts } = setup({ list: [project({ project: { slug: 'cucina', title: 'Cucina nuova' } })], accept: (_b, current) => accepted(current, { kind: 'project', slug: 'cucina' }) });
    const scope = await card();
    expect(scope.queryByRole('button', { name: 'Modifica' })).toBeNull();
    fireEvent.click(button(scope, 'Aggiungi a Cucina nuova'));
    expect(await scope.findByText('Aggiunto a Cucina nuova.')).toBeTruthy();
    expect(scope.getByRole('link', { name: 'Apri il progetto' }).getAttribute('href')).toBe('/progetti/cucina');
    expect(posts()[0].body).toEqual({});
  });

  it('senza `notes` né `project`, o con campi in più, la scheda regge', async () => {
    setup({ list: [{ ...proposal({ type: 'project' }), novita: { a: 1 } } as Proposal] });
    const scope = await card();
    expect(button(scope, 'Crea il progetto')).toBeTruthy();
    expect(scope.queryByRole('list', { name: 'Dagli appunti' })).toBeNull();
  });

  it('dati privati: chiede, e col sì rimanda le stesse correzioni con allow_exit', async () => {
    const { posts } = setup({ list: [project()], accept: (body, current) => (body.allow_exit ? created(body, current) : denied(true)) });
    const scope = await card();
    fireEvent.click(button(scope, 'Modifica'));
    type(scope, 'Titolo', 'Pane');
    fireEvent.click(button(scope, 'Crea il progetto'));
    expect(await screen.findByRole('alertdialog')).toBeTruthy();
    expect(dialog().getByText(/repository git/).textContent).toContain('Uscita verso il repository dei progetti.');
    expect(posts()).toHaveLength(1);
    fireEvent.click(dialog().getByRole('button', { name: 'Invia lo stesso' }));
    expect(await scope.findByText('Progetto creato.')).toBeTruthy();
    expect(posts().map((r) => r.body)).toEqual([{ title: 'Pane' }, { title: 'Pane', allow_exit: true }]);
  });

  it('con un no la proposta resta in attesa', async () => {
    const { posts } = setup({ list: [project()], accept: () => denied(true) });
    const scope = await card();
    fireEvent.click(button(scope, 'Crea il progetto'));
    fireEvent.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Annulla' }));
    await waitFor(() => expect(button(scope, 'Crea il progetto').disabled).toBe(false));
    expect(scope.queryByRole('alert')).toBeNull();
    expect(posts()).toHaveLength(1);
  });

  it('senza can_override spiega soltanto', async () => {
    const { posts } = setup({ list: [project()], accept: () => denied(false) });
    const scope = await card();
    fireEvent.click(button(scope, 'Crea il progetto'));
    expect((await scope.findByRole('alert')).textContent).toBe('Uscita verso il repository dei progetti.');
    expect(screen.queryByRole('alertdialog')).toBeNull();
    expect(posts()).toHaveLength(1);
  });

  it('il runner non risponde: il suo errore, e la proposta resta', async () => {
    setup({ list: [project()], accept: fail(502, 'runner_unreachable', 'testo del server') });
    const scope = await card();
    fireEvent.click(button(scope, 'Crea il progetto'));
    expect((await scope.findByRole('alert')).textContent).toContain('Il runner non risponde');
    expect(button(scope, 'Crea il progetto').disabled).toBe(false);
  });

  it('già accettata altrove: il risultato, non un errore', async () => {
    setup({ list: [project()], accept: (_b, current) => accepted(current, { kind: 'project', slug: 'il-pane' }, true) });
    const scope = await card();
    fireEvent.click(button(scope, 'Crea il progetto'));
    expect(await scope.findByText('Era già stata accettata.')).toBeTruthy();
    expect(scope.getByRole('link', { name: 'Apri il progetto' })).toBeTruthy();
  });
});

describe('proposte della revisione', () => {
  const EVIDENCE = [
    { thread_id: 'thread_finto_1', title: 'Previsioni di domani', quote: 'no, intendevo domani', summary: 'Ha risposto per il giorno sbagliato.' },
    { thread_id: 'thread_finto_2', title: '', quote: 'ancora il giorno sbagliato', summary: 'Stesso errore.' },
  ];
  const reviewed = (over: Partial<Proposal> = {}) =>
    proposal({ type: 'rule', title: 'Chiedi sempre il giorno', quote: '', reason: '', source_id: 'review', tool: 'meteo__previsioni', evidence: EVIDENCE, ...over });

  it('una regola: lo strumento, le prove con i link, niente data e niente nome grezzo della fonte', async () => {
    const { onOpenConversation, posts } = setup({
      list: [reviewed()],
      accept: (_b, current) => accepted(current, { kind: 'rule', procedure_id: 3, created: true }),
    });
    const scope = await card();
    expect(scope.getByText('Regola')).toBeTruthy();
    expect(scope.getByText('meteo__previsioni').parentElement!.textContent).toBe('Strumento: meteo__previsioni');
    expect(scope.getByText(/^Dalla revisione · /)).toBeTruthy();
    expect(scope.queryByText(/(^| )review( |$)/)).toBeNull();

    const items = within(scope.getByRole('list', { name: 'Dalle conversazioni' })).getAllByRole('listitem');
    expect(items).toHaveLength(2);
    expect(within(items[0]).getByText('«no, intendevo domani»')).toBeTruthy();
    expect(within(items[0]).getByText('Ha risposto per il giorno sbagliato.')).toBeTruthy();
    const link = within(items[0]).getByRole('link', { name: 'Previsioni di domani' });
    expect(link.getAttribute('href')).toBe('/c/thread_finto_1');
    fireEvent.click(link);
    expect(onOpenConversation).toHaveBeenCalledWith('thread_finto_1');
    // Senza titolo il link ha comunque un nome
    expect(within(items[1]).getByRole('link', { name: 'Apri la conversazione' }).getAttribute('href')).toBe('/c/thread_finto_2');

    fireEvent.click(button(scope, 'Modifica'));
    expect(scope.getByLabelText('Titolo')).toBeTruthy();
    expect(scope.queryByLabelText('Giorno')).toBeNull();
    fireEvent.click(button(scope, 'Aggiungi la regola'));
    expect(await scope.findByText('Regola aggiunta.')).toBeTruthy();
    expect(scope.getByRole('link', { name: 'Apri la memoria' }).getAttribute('href')).toBe('/memoria');
    expect(posts()[0].body).toEqual({});
    // Decisa, le prove restano
    expect(scope.getByRole('link', { name: 'Previsioni di domani' })).toBeTruthy();
  });

  it('una regola che c\'era già lo dice, con il link alla memoria', async () => {
    setup({ list: [reviewed()], accept: (_b, current) => accepted(current, { kind: 'rule', procedure_id: 3, created: false }) });
    const scope = await card();
    fireEvent.click(button(scope, 'Aggiungi la regola'));
    expect(await scope.findByText("C'era già.")).toBeTruthy();
    expect(scope.getByRole('link', { name: 'Apri la memoria' })).toBeTruthy();
  });

  it('una correzione: «Segna da fare», senza data, e finisce tra gli appunti', async () => {
    const { posts } = setup({
      list: [reviewed({ type: 'fix', tool: undefined, title: 'Il giorno si sbaglia' })],
      accept: (_b, current) => accepted(current, { kind: 'note', created: true }),
    });
    const scope = await card();
    expect(scope.getByText('Correzione')).toBeTruthy();
    expect(scope.queryByText(/Strumento:/)).toBeNull();
    expect(scope.getByText(/^Dalla revisione · /)).toBeTruthy();
    expect(scope.getByRole('link', { name: 'Previsioni di domani' })).toBeTruthy();
    fireEvent.click(button(scope, 'Modifica'));
    expect(scope.queryByLabelText('Giorno')).toBeNull();
    fireEvent.click(button(scope, 'Segna da fare'));
    expect(await scope.findByText('Segnato tra gli appunti.')).toBeTruthy();
    expect(scope.getByRole('link', { name: 'Apri gli appunti' })).toBeTruthy();
    expect(posts()[0].body).toEqual({});
  });

  it.each([
    ['rule', 'Aggiungi la regola', undefined],
    ['rule', 'Aggiungi la regola', []],
    ['fix', 'Segna da fare', undefined],
    ['fix', 'Segna da fare', []],
  ] as const)('%s senza prove: la scheda regge', async (kind, action, evidence) => {
    setup({ list: [reviewed({ type: kind, evidence: evidence && [...evidence] })] });
    const scope = await card();
    expect(button(scope, action)).toBeTruthy();
    expect(scope.queryByRole('list', { name: 'Dalle conversazioni' })).toBeNull();
    expect(scope.queryByText('Dalle conversazioni')).toBeNull();
  });
});
