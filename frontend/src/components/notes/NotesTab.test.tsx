// La scheda «Appunti»: si scrive, si cerca, si archivia; ogni azione che non riesce torna indietro; da più appunti
// scelti nasce un progetto, e se sono privati prima si chiede.
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { Note } from '../../api/notes';
import { jsonResponse, mockBackend, type RecordedRequest } from '../../test/backend';
import { manyNotes, note } from '../../test/notes';
import { ProjectsView } from '../projects/ProjectsView';

interface Options {
  notes?: Note[];
  create?: (r: RecordedRequest) => Response | Promise<Response>;
  change?: (r: RecordedRequest) => Response | Promise<Response>;
  remove?: () => Response;
  project?: (r: RecordedRequest) => Response;
  suggest?: () => Response;
  list?: (r: RecordedRequest) => Response | Promise<Response> | undefined;
}

const fail = (status: number, code: string, message = 'testo del server', extra: Record<string, unknown> = {}) =>
  jsonResponse({ detail: { code, message, ...extra } }, status);

/** Un server di appunti con la sua memoria: filtra, cerca e pagina come quello vero. */
function setup({ notes = [], create, change, remove, project, suggest, list }: Options = {}) {
  let stored = [...notes];
  const onOpenConversation = vi.fn();
  const idOf = (path: string) => path.split('/')[3];
  const backend = mockBackend(
    {
      'GET /v1/notes': (req) => {
        const override = list?.(req);
        if (override) return override;
        const params = new URLSearchParams(req.search);
        const query = (params.get('query') ?? '').toLowerCase();
        const found = stored.filter((n) => n.status === params.get('status') && n.text.toLowerCase().includes(query));
        const offset = Number(params.get('offset') ?? 0);
        return jsonResponse({ notes: found.slice(offset, offset + Number(params.get('limit'))), total: found.length });
      },
      'POST /v1/notes': (req) => {
        if (create) return create(req);
        const made = note({ id: `note_new_${stored.length}`, text: req.body.text, created_at: '2026-12-24T12:00:00+00:00' });
        stored = [made, ...stored];
        return jsonResponse({ note: made, created: true }, 201);
      },
      'POST /v1/notes/project': (req) => (project ? project(req) : jsonResponse({ project: { slug: 'il-pane' } }, 201)),
      'POST /v1/notes/suggest': () => (suggest ? suggest() : jsonResponse({ started: true }, 202)),
    },
    [
      [
        /^\/v1\/notes\/note_[^/]+$/,
        (req) => {
          if (req.method === 'DELETE') {
            if (remove) return remove();
            stored = stored.filter((n) => n.id !== idOf(req.path));
            return new Response(null, { status: 204 });
          }
          if (change) return change(req);
          stored = stored.map((n) => (n.id === idOf(req.path) ? { ...n, ...req.body } : n));
          return jsonResponse(stored.find((n) => n.id === idOf(req.path)));
        },
      ],
    ],
  );
  render(<ProjectsView slug={null} tab="notes" onOpenConversation={onOpenConversation} />);
  const sent = (method: string, path: RegExp | string = /^\/v1\/notes/) =>
    backend.requests.filter((r) => r.method === method && (typeof path === 'string' ? r.path === path : path.test(r.path)));
  /** Le letture dell'elenco, senza quelle del numero sulla scheda. */
  const reads = () => sent('GET', '/v1/notes').filter((r) => !r.search.includes('limit=1&') && !r.search.endsWith('limit=1'));
  return { ...backend, sent, reads, onOpenConversation };
}

const card = async (id = 'note_1') => within(await screen.findByTestId(`note-${id}`));
const items = () => within(screen.getByRole('list', { name: 'Appunti' })).getAllByRole('listitem');
const field = () => screen.getByRole('textbox', { name: 'Nuovo appunto' }) as HTMLTextAreaElement;
const write = (text: string) => fireEvent.change(field(), { target: { value: text } });
const enter = (shiftKey = false) => fireEvent.keyDown(field(), { key: 'Enter', shiftKey });
const press = (name: string | RegExp) => fireEvent.click(screen.getByRole('button', { name }));
const tab = () => screen.getByRole('link', { name: /^Appunti/ });
const choose = async (id: string) => fireEvent.click((await card(id)).getByRole('checkbox'));
const form = () => within(screen.getByRole('form', { name: 'Progetto dagli appunti' }));
const dialog = () => within(screen.getByRole('alertdialog'));

beforeEach(() => {
  Element.prototype.scrollIntoView = vi.fn();
});
afterEach(() => {
  cleanup();
  window.history.replaceState(null, '', '/');
});

describe('la scheda e il suo numero', () => {
  it('le due schede sono link con la loro URL, e il numero è quello degli appunti aperti', async () => {
    const { sent } = setup({ notes: [...manyNotes(3), note({ id: 'note_a', status: 'archived' })] });
    expect(tab().getAttribute('href')).toBe('/progetti?scheda=appunti');
    expect(tab().getAttribute('aria-current')).toBe('page');
    expect(screen.getByRole('link', { name: 'Progetti' }).getAttribute('href')).toBe('/progetti');
    await waitFor(() => expect(tab().textContent).toBe('Appunti3 aperti'));
    expect(sent('GET', '/v1/notes').some((r) => r.search === '?status=open&limit=1')).toBe(true);
  });

  it('il numero segue ciò che si fa', async () => {
    setup({ notes: manyNotes(2) });
    await waitFor(() => expect(tab().textContent).toBe('Appunti2 aperti'));
    fireEvent.click((await card('note_0')).getByRole('button', { name: 'Archivia' }));
    await waitFor(() => expect(tab().textContent).toBe('Appunti1 aperti'));
    write('Un altro');
    enter();
    await waitFor(() => expect(tab().textContent).toBe('Appunti2 aperti'));
  });

  it('senza appunti dice che cos’è un appunto e i tre modi per farne uno', async () => {
    setup();
    expect(await screen.findByText('Nessun appunto aperto')).toBeTruthy();
    const text = document.body.textContent!;
    expect(text).toContain('qualcosa su cui tornare');
    expect(text).toContain('scrivendolo qui sopra');
    expect(text).toContain('/note');
    expect(text).toContain("chiedendo all'assistente");
    expect(tab().textContent).toBe('Appunti');
  });
});

describe('scrivere un appunto', () => {
  it('Invio manda, e il nuovo è subito in cima senza rileggere l’elenco', async () => {
    const { sent, reads } = setup({ notes: manyNotes(2) });
    await card('note_0');
    write('  Fare il pane ');
    enter();
    await waitFor(() => expect(items()[0].textContent).toContain('Fare il pane'));
    expect(items()).toHaveLength(3);
    expect(sent('POST', '/v1/notes').map((r) => r.body)).toEqual([{ text: 'Fare il pane' }]);
    expect(field().value).toBe('');
    expect(reads()).toHaveLength(1);
  });

  it('Maiusc+Invio va a capo, un testo vuoto non parte e due Invii mandano una volta', async () => {
    const { sent } = setup();
    write('riga');
    enter(true);
    write('   ');
    enter();
    expect(sent('POST')).toHaveLength(0);
    write('una volta');
    enter();
    enter();
    await waitFor(() => expect(field().value).toBe(''));
    expect(sent('POST')).toHaveLength(1);
  });

  it('il contatore compare solo vicino al limite di 2000 caratteri', () => {
    setup();
    expect(field().maxLength).toBe(2000);
    write('a'.repeat(1799));
    expect(screen.queryByText(/\/ 2000/)).toBeNull();
    write('a'.repeat(1800));
    expect(screen.getByText('1800 / 2000')).toBeTruthy();
  });

  it('non salvato: il testo resta e si vede perché', async () => {
    setup({ create: () => fail(422, 'invalid', 'Il testo non va bene.') });
    write('Da tenere');
    enter();
    expect((await screen.findByRole('alert')).textContent).toBe('Il testo non va bene.');
    expect(field().value).toBe('Da tenere');
  });

  it('c’era già: si evidenzia quello, senza doppioni', async () => {
    const notes = manyNotes(3);
    setup({ notes, create: () => jsonResponse({ note: notes[2], created: false }) });
    await card('note_2');
    expect(screen.queryByText("C'era già: è questo.")).toBeNull();
    write('Appunto numero 2');
    enter();
    const found = await card('note_2');
    expect(await found.findByText("C'era già: è questo.")).toBeTruthy();
    expect(items()).toHaveLength(3);
    expect(items()[2].getAttribute('aria-current')).toBe('true');
    expect(items()[0].getAttribute('aria-current')).toBeNull();
  });

  it('c’era già ma non è tra i caricati: sta in cima, evidenziato, e la pagina dopo non ne salta uno', async () => {
    const notes = manyNotes(60);
    const { reads } = setup({ notes, create: () => jsonResponse({ note: notes[55], created: false }) });
    await card('note_0');
    write('Appunto numero 55');
    enter();
    await waitFor(() => expect(items()[0].textContent).toContain('Appunto numero 55'));
    expect(items()).toHaveLength(51);
    press('Mostra altri');
    await waitFor(() => expect(items()).toHaveLength(60));
    expect(reads().at(-1)!.search).toContain('offset=50');
    // Arrivato con la sua pagina sta al suo posto, una volta sola
    expect(items()[55].textContent).toContain('Appunto numero 55');
  });

  it('scritto guardando gli archiviati, si torna agli aperti dove lo si vede', async () => {
    setup({ notes: [note({ id: 'note_a', status: 'archived', text: 'Vecchio' })] });
    press('Archiviati');
    await card('note_a');
    write('Nuovo di zecca');
    enter();
    expect(await screen.findByText('Nuovo di zecca')).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Aperti' }).getAttribute('aria-pressed')).toBe('true');
  });
});

describe('leggere l’elenco', () => {
  it('50 per volta, con «Mostra altri»', async () => {
    const { reads } = setup({ notes: manyNotes(60) });
    await card('note_0');
    expect(items()).toHaveLength(50);
    expect(reads()[0].search).toContain('status=open&limit=50&offset=0');
    press('Mostra altri');
    await waitFor(() => expect(items()).toHaveLength(60));
    expect(reads().at(-1)!.search).toContain('offset=50');
    expect(screen.queryByRole('button', { name: 'Mostra altri' })).toBeNull();
  });

  it('la ricerca va al server quando si smette di scrivere', async () => {
    const { reads } = setup({ notes: [note(), note({ id: 'note_2', text: 'Cambiare le gomme' })] });
    await card('note_2');
    const search = screen.getByRole('searchbox', { name: 'Cerca negli appunti' });
    for (const value of ['g', 'go', 'gom']) fireEvent.change(search, { target: { value } });
    await waitFor(() => expect(screen.queryByTestId('note-note_1')).toBeNull());
    expect(reads().map((r) => new URLSearchParams(r.search).get('query'))).toEqual([null, 'gom']);
    fireEvent.change(search, { target: { value: 'niente così' } });
    expect(await screen.findByText('Nessun appunto con queste parole.')).toBeTruthy();
    expect(screen.queryByText('Nessun appunto aperto')).toBeNull();
  });

  it('una lettura superata non scrive sopra quella nuova', async () => {
    let release!: (r: Response) => void;
    setup({
      notes: [note({ id: 'note_u', status: 'used', project_slug: 'casa' })],
      list: (r) => (r.search.includes('status=open&limit=50') ? new Promise<Response>((resolve) => (release = resolve)) : undefined),
    });
    press('Nei progetti');
    await card('note_u');
    await act(async () => release(jsonResponse({ notes: [note()], total: 1 })));
    expect(screen.queryByTestId('note-note_1')).toBeNull();
    expect(screen.getByTestId('note-note_u')).toBeTruthy();
  });

  it('non caricato: lo dice e fa riprovare', async () => {
    let broken = true;
    setup({ notes: [note()], list: () => (broken ? fail(500, 'boom', 'Database occupato') : undefined) });
    expect((await screen.findByRole('alert')).textContent).toContain('Appunti non caricati: Database occupato');
    broken = false;
    press('Riprova');
    expect(await screen.findByTestId('note-note_1')).toBeTruthy();
  });

  it('da dove viene, a parole; un’origine sconosciuta non rompe niente', async () => {
    setup({
      notes: [
        note({ id: 'note_c', origin: 'chat', origin_thread: 'thread_7' }),
        note({ id: 'note_t', origin: 'telegram' }),
        note({ id: 'note_d', origin: 'device', origin_name: 'Altoparlante' }),
        note({ id: 'note_p', origin: 'proposal', label: 'private', untrusted: true }),
        { ...note({ id: 'note_x', origin: 'satellite' }), novita: true } as Note,
      ],
    });
    const chat = await card('note_c');
    expect(chat.getByText('dalla chat')).toBeTruthy();
    const link = chat.getByRole('link', { name: 'Apri la conversazione' });
    expect(link.getAttribute('href')).toBe('/c/thread_7');
    expect((await card('note_t')).getByText('da Telegram')).toBeTruthy();
    expect((await card('note_d')).getByText('da Altoparlante')).toBeTruthy();
    expect((await card('note_p')).getByText('da una proposta')).toBeTruthy();
    const unknown = await card('note_x');
    expect(unknown.getByText('Imparare a fare il pane')).toBeTruthy();
    expect(unknown.queryByText(/^da|satellite/)).toBeNull();
    expect(unknown.getByRole('button', { name: 'Archivia' })).toBeTruthy();
  });

  it('il link della conversazione la apre passando da chi conosce l’elenco', async () => {
    const { onOpenConversation } = setup({ notes: [note({ origin: 'chat', origin_thread: 'thread_7' })] });
    fireEvent.click((await card()).getByRole('link', { name: 'Apri la conversazione' }));
    expect(onOpenConversation).toHaveBeenCalledWith('thread_7');
  });

  it('solo un appunto privato ha il segno', async () => {
    setup({ notes: [note({ id: 'note_p', label: 'private' }), note({ id: 'note_i', label: 'internal' }), note({ id: 'note_n', label: undefined })] });
    expect((await card('note_p')).getByTestId('sensitivity-chip').textContent).toBe('Privati');
    expect((await card('note_i')).queryByTestId('sensitivity-chip')).toBeNull();
    expect((await card('note_n')).queryByTestId('sensitivity-chip')).toBeNull();
  });

  it('un testo lungo è piegato e «Mostra tutto» lo apre', async () => {
    const long = `${'parola '.repeat(60)}FINE`;
    setup({ notes: [note({ text: long }), note({ id: 'note_2', text: 'a\nb\nc\nd\ne\nsesta' })] });
    const first = await card();
    expect(first.queryByText(/FINE/)).toBeNull();
    fireEvent.click(first.getByRole('button', { name: 'Mostra tutto' }));
    expect(first.getByText(/FINE/)).toBeTruthy();
    expect((await card('note_2')).queryByText(/sesta/)).toBeNull();
    fireEvent.click(first.getByRole('button', { name: 'Mostra meno' }));
    expect(first.queryByText(/FINE/)).toBeNull();
  });

  it('in un progetto restano il link e «Elimina», senza scelta', async () => {
    setup({ notes: [note({ status: 'used', project_slug: 'casa-nuova' })] });
    press('Nei progetti');
    const used = await card();
    expect(used.getByRole('link', { name: 'Nel progetto casa-nuova' }).getAttribute('href')).toBe('/progetti/casa-nuova');
    expect(used.getAllByRole('button').map((b) => b.textContent!.trim())).toEqual(['Elimina']);
    expect(used.queryByRole('checkbox')).toBeNull();
  });
});

describe('le azioni su un appunto', () => {
  const edit = async (text: string) => {
    fireEvent.click((await card()).getByRole('button', { name: 'Modifica' }));
    fireEvent.change((await card()).getByRole('textbox', { name: "Testo dell'appunto" }), { target: { value: text } });
    fireEvent.click((await card()).getByRole('button', { name: 'Salva' }));
  };

  it('si corregge sul posto', async () => {
    const { sent } = setup({ notes: [note()] });
    await edit('Imparare a fare la focaccia');
    expect((await card()).getByText('Imparare a fare la focaccia')).toBeTruthy();
    await waitFor(() => expect(sent('PATCH').map((r) => r.body)).toEqual([{ text: 'Imparare a fare la focaccia' }]));
  });

  it('correzione non riuscita: torna il testo di prima e il modulo si riapre con ciò che si era scritto', async () => {
    let answer!: (r: Response) => void;
    setup({ notes: [note()], change: () => new Promise<Response>((resolve) => (answer = resolve)) });
    await edit('Altro testo');
    const found = await card();
    // Si vede subito, prima della risposta
    expect(found.getByText('Altro testo')).toBeTruthy();
    await act(async () => answer(fail(500, 'boom', 'Non ora')));
    expect((found.getByRole('textbox', { name: "Testo dell'appunto" }) as HTMLTextAreaElement).value).toBe('Altro testo');
    expect(found.getByRole('alert').textContent).toBe('Non ora');
    fireEvent.click(found.getByRole('button', { name: 'Annulla' }));
    expect(found.getByText('Imparare a fare il pane')).toBeTruthy();
  });

  it('archivia e ripristina', async () => {
    const { sent } = setup({ notes: [note()] });
    fireEvent.click((await card()).getByRole('button', { name: 'Archivia' }));
    expect(screen.queryByTestId('note-note_1')).toBeNull();
    press('Archiviati');
    fireEvent.click((await card()).getByRole('button', { name: 'Ripristina' }));
    expect(screen.queryByTestId('note-note_1')).toBeNull();
    await waitFor(() => expect(sent('PATCH').map((r) => r.body)).toEqual([{ status: 'archived' }, { status: 'open' }]));
  });

  it.each([
    ['Aperti', 'open', 'Archivia'],
    ['Archiviati', 'archived', 'Ripristina'],
  ] as const)('%s: se «%s» non riesce l’appunto torna al suo posto', async (filter, status, action) => {
    setup({ notes: manyNotes(3, { status }), change: () => fail(500, 'boom', 'Non ora') });
    press(filter);
    fireEvent.click((await card('note_1')).getByRole('button', { name: action }));
    expect(screen.queryByTestId('note-note_1')).toBeNull();
    expect((await (await card('note_1')).findByRole('alert')).textContent).toBe('Non ora');
    expect(items().map((li) => li.getAttribute('data-testid'))).toEqual(['note-note_0', 'note-note_1', 'note-note_2']);
  });

  it('elimina solo dopo la conferma', async () => {
    const { sent } = setup({ notes: [note()] });
    fireEvent.click((await card()).getByRole('button', { name: 'Elimina' }));
    fireEvent.click(dialog().getByRole('button', { name: 'Annulla' }));
    expect(sent('DELETE')).toHaveLength(0);
    fireEvent.click((await card()).getByRole('button', { name: 'Elimina' }));
    expect(dialog().getByText(/Imparare a fare il pane/)).toBeTruthy();
    await act(async () => fireEvent.click(dialog().getByRole('button', { name: 'Elimina' })));
    expect(screen.queryByTestId('note-note_1')).toBeNull();
    expect(sent('DELETE').map((r) => r.path)).toEqual(['/v1/notes/note_1']);
  });

  it('eliminazione non riuscita: l’appunto ricompare', async () => {
    setup({ notes: [note()], remove: () => fail(500, 'boom', 'Non ora') });
    fireEvent.click((await card()).getByRole('button', { name: 'Elimina' }));
    await act(async () => fireEvent.click(dialog().getByRole('button', { name: 'Elimina' })));
    expect((await (await card()).findByRole('alert')).textContent).toBe('Non ora');
  });

  it('finito in un progetto nel frattempo: lo dice e rilegge l’elenco', async () => {
    const { reads } = setup({ notes: [note()], change: () => fail(409, 'note_used') });
    fireEvent.click((await card()).getByRole('button', { name: 'Archivia' }));
    expect((await screen.findByRole('alert')).textContent).toBe("Un appunto è già in un progetto: aggiorno l'elenco.");
    await waitFor(() => expect(reads()).toHaveLength(2));
  });
});

describe('creare un progetto dagli appunti scelti', () => {
  const notes = () => manyNotes(3);
  const open = async () => {
    await choose('note_0');
    await choose('note_2');
    press('Crea un progetto');
  };
  const submit = async (title = ' Il pane ') => {
    fireEvent.change(form().getByLabelText('Titolo'), { target: { value: title } });
    await act(async () => fireEvent.click(form().getByRole('button', { name: 'Crea il progetto' })));
  };

  it('la barra conta i scelti e la scelta resta cercando', async () => {
    setup({ notes: notes() });
    await card('note_0');
    expect(screen.queryByRole('region', { name: 'Appunti scelti' })).toBeNull();
    await choose('note_0');
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'numero 2' } });
    await waitFor(() => expect(screen.queryByTestId('note-note_0')).toBeNull());
    await choose('note_2');
    expect(within(screen.getByRole('region', { name: 'Appunti scelti' })).getByText('2 scelti')).toBeTruthy();
    press('Annulla la scelta');
    expect(screen.queryByRole('region', { name: 'Appunti scelti' })).toBeNull();
    expect((await card('note_2')).getByRole('checkbox')).toHaveProperty('checked', false);
  });

  it('titolo, obiettivo e gli appunti sotto; poi si va al progetto', async () => {
    const { sent } = setup({ notes: notes() });
    write('a metà');
    await open();
    // Ciò che si stava scrivendo non va perso
    expect(field().value).toBe('a metà');
    const chosen = within(form().getByRole('list', { name: 'Appunti scelti' }));
    expect(chosen.getAllByRole('listitem').map((li) => li.textContent)).toEqual(['Appunto numero 0', 'Appunto numero 2']);
    expect(form().getByRole('button', { name: 'Crea il progetto' })).toHaveProperty('disabled', true);
    await submit();
    expect(sent('POST', '/v1/notes/project').map((r) => r.body)).toEqual([{ note_ids: ['note_0', 'note_2'], title: 'Il pane' }]);
    expect(window.location.pathname).toBe('/progetti/il-pane');
  });

  it('l’obiettivo parte se c’è, e un appunto si può togliere dalla scelta', async () => {
    const { sent } = setup({ notes: notes() });
    await open();
    press('Togli dalla scelta: Appunto numero 0');
    fireEvent.change(form().getByLabelText('Obiettivo'), { target: { value: ' Sfornare ' } });
    await submit();
    expect(sent('POST', '/v1/notes/project')[0].body).toEqual({ note_ids: ['note_2'], title: 'Il pane', goal: 'Sfornare' });
  });

  const denied = (canOverride: boolean) => () => fail(409, 'flow_denied', 'Uscita verso il repository dei progetti.', { can_override: canOverride });

  it('dati privati: chiede, e solo col sì rimanda con allow_exit', async () => {
    const { sent } = setup({ notes: notes(), project: (r) => (r.body.allow_exit ? jsonResponse({ project: { slug: 'il-pane' } }, 201) : denied(true)()) });
    await open();
    await submit();
    const question = dialog().getByText(/repository git/).textContent!;
    expect(question).toContain('Uscita verso il repository dei progetti.');
    expect(dialog().getByText('Gli appunti contengono dati privati')).toBeTruthy();
    expect(sent('POST', '/v1/notes/project')).toHaveLength(1);
    await act(async () => fireEvent.click(dialog().getByRole('button', { name: 'Invia lo stesso' })));
    expect(sent('POST', '/v1/notes/project').map((r) => r.body.allow_exit)).toEqual([undefined, true]);
    expect(window.location.pathname).toBe('/progetti/il-pane');
  });

  it('con un no resta tutto com’era', async () => {
    const { sent } = setup({ notes: notes(), project: denied(true) });
    await open();
    await submit();
    await act(async () => fireEvent.click(dialog().getByRole('button', { name: 'Annulla' })));
    expect(sent('POST', '/v1/notes/project')).toHaveLength(1);
    expect(form().getByLabelText('Titolo')).toHaveProperty('value', ' Il pane ');
    expect(window.location.pathname).toBe('/');
  });

  it('senza can_override spiega soltanto', async () => {
    const { sent } = setup({ notes: notes(), project: denied(false) });
    await open();
    await submit();
    expect(screen.queryByRole('alertdialog')).toBeNull();
    expect(form().getByRole('alert').textContent).toBe('Uscita verso il repository dei progetti.');
    expect(sent('POST', '/v1/notes/project')).toHaveLength(1);
  });

  it('runner spento: il suo errore in italiano', async () => {
    setup({ notes: notes(), project: () => fail(502, 'runner_unreachable') });
    await open();
    await submit();
    expect(form().getByRole('alert').textContent).toContain('Il runner non risponde');
  });

  it('uno è già in un progetto: la scelta si azzera e l’elenco si rilegge', async () => {
    const { reads } = setup({ notes: notes(), project: () => fail(409, 'note_used') });
    await open();
    await submit();
    expect((await screen.findByRole('alert')).textContent).toBe("Un appunto è già in un progetto: aggiorno l'elenco. Scegli di nuovo.");
    expect(screen.queryByRole('form', { name: 'Progetto dagli appunti' })).toBeNull();
    expect(screen.queryByRole('region', { name: 'Appunti scelti' })).toBeNull();
    expect(reads().length).toBeGreaterThan(1);
  });
});

describe('«Cerca progetti negli appunti»', () => {
  const search = () => act(async () => press('Cerca progetti negli appunti'));

  it('dice che sta cercando e che il risultato sarà in Proposte', async () => {
    const { sent } = setup();
    await search();
    expect(screen.getByText('Sto cercando. Quello che trovo sarà in Proposte.')).toBeTruthy();
    expect(screen.getByRole('link', { name: 'Apri le proposte' }).getAttribute('href')).toBe('/proposte');
    expect(sent('POST', '/v1/notes/suggest')).toHaveLength(1);
  });

  it.each([
    ['running', 'Sto già cercando. Quello che trovo sarà in Proposte.', true],
    ['too_few', 'Servono almeno due appunti aperti per cercare un progetto.', false],
  ] as const)('rifiuto %s, a parole', async (reason, text, link) => {
    setup({ suggest: () => jsonResponse({ started: false, reason }) });
    await search();
    expect(screen.getByText(text)).toBeTruthy();
    expect(screen.queryByRole('link', { name: 'Apri le proposte' }) !== null).toBe(link);
  });

  it('non riuscita: l’errore', async () => {
    setup({ suggest: () => fail(500, 'boom', 'Il modello locale non risponde') });
    await search();
    expect(screen.getByRole('alert').textContent).toBe('Il modello locale non risponde');
  });
});
