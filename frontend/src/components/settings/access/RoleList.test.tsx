// La sezione «Ruoli» di Impostazioni > Accesso (docs/users/U4_ROLES_CONTRACT.md, 1, 2, 4 e 5).
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { RoleInfo, RoleTool } from '../../../api/roles';
import { jsonResponse, mockBackend } from '../../../test/backend';
import { UsersSection } from './UsersSection';

afterEach(cleanup);

const limits = { turns_per_day: 30, turn_seconds: 120, max_input_chars: 2000, max_answer_tokens: 2048, keep_days: 0, telegram: false, alongside: false };
const ADMIN: RoleInfo = { id: 'admin', label: 'Amministratore', builtin: true, users: 1, tools: {}, ...limits };
const GUEST: RoleInfo = { id: 'guest', label: 'Ospite', builtin: true, users: 0, tools: { web_search: 'free' }, ...limits };
const family = (over: Partial<RoleInfo> = {}): RoleInfo => ({
  id: 'r_ab12', label: 'Famiglia', builtin: false, users: 2, tools: { web_search: 'free', casa__accendi: 'ask' }, ...limits, keep_days: 30, ...over,
});

const tool = (name: string, title: string, over: Partial<RoleTool> = {}): RoleTool => ({
  name, title, description: `Descrizione di ${title}`, server: 'casa', kind: 'read', access: ['free', 'ask'], private: false, ...over,
});
const TOOLS = [
  tool('web_search', 'Ricerca web', { server: null }),
  tool('casa__accendi', 'Accendi', { kind: 'write' }),
  tool('casa__stato', 'Stato della casa', { private: true }),
  tool('video__cancella', 'Cancella un video', { server: 'video', kind: 'write', access: ['ask'] }),
];

type Answer = () => Response;

function setup({ roles = [ADMIN, GUEST, family()], tools = TOOLS, post, put, remove }: {
  roles?: RoleInfo[]; tools?: RoleTool[]; post?: Answer; put?: Answer; remove?: Answer;
} = {}) {
  const data = { roles };
  const notify = vi.fn();
  const backend = mockBackend({
    'GET /v1/auth/users': () => jsonResponse({ users: [] }),
    'GET /v1/roles': () => jsonResponse({ roles: data.roles, tools }),
    // Come il backend: il ruolo salvato torna nella risposta ed è già nell'elenco riletto
    'POST /v1/roles':
      post ??
      ((_req, init) => {
        const role = { ...JSON.parse(String(init?.body)), id: 'r_new', builtin: false, users: 0 };
        data.roles = [...data.roles, role];
        return jsonResponse({ role }, 201);
      }),
    'PUT /v1/roles/r_ab12': put ?? (() => jsonResponse({ role: family() })),
    'DELETE /v1/roles/r_ab12':
      remove ??
      (() => {
        data.roles = data.roles.filter((r) => r.id !== 'r_ab12');
        return new Response(null, { status: 204 });
      }),
  });
  render(<UsersSection notify={notify} />);
  const sent = (method: string) => backend.requests.filter((r) => r.method === method);
  return { notify, sent };
}

const button = (name: string | RegExp) => screen.getByRole('button', { name });
const press = async (name: string | RegExp) => fireEvent.click(await screen.findByRole('button', { name }));
const save = () => fireEvent.click(button('Salva il ruolo'));
const name = () => screen.getByLabelText('Nome del ruolo') as HTMLInputElement;
const card = (title: string) => within(screen.getByRole('group', { name: title }));
const pick = (title: string, choice: string) => fireEvent.click(card(title).getByRole('radio', { name: choice }));
const chosen = (title: string) => (card(title).getAllByRole('radio') as HTMLInputElement[]).find((r) => r.checked)?.parentElement?.textContent;
const failure = (status: number, detail: object) => () => jsonResponse({ detail }, status);

describe('un servizio senza livello di riservatezza', () => {
  it('lo dice una volta, solo per quel servizio', async () => {
    setup({ tools: [...TOOLS, tool('gioco__stato', 'Stato', { server: 'gioco', one_way: true }), tool('gioco__dai', 'Dai', { server: 'gioco', one_way: true })] });
    await press(/Nuovo ruolo/);
    expect(screen.getAllByText(/Dà dati che non può ricevere/)).toHaveLength(1);
    expect(within(screen.getByRole('group', { name: 'gioco' })).getByText(/Dà dati che non può ricevere/)).toBeTruthy();
  });
});

describe('elenco dei ruoli', () => {
  it('`admin` non si tocca, l\'ospite si può solo copiare, gli altri si modificano', async () => {
    setup();
    const admin = within(await screen.findByTestId('role-admin'));
    expect(admin.queryByRole('button')).toBeNull();
    const guest = within(screen.getByTestId('role-guest'));
    expect(guest.getAllByRole('button').map((b) => b.getAttribute('aria-label'))).toEqual(['Copia il ruolo Ospite']);
    const mine = within(screen.getByTestId('role-r_ab12'));
    expect(mine.getAllByRole('button').map((b) => b.getAttribute('aria-label'))).toEqual([
      'Modifica il ruolo Famiglia',
      'Copia il ruolo Famiglia',
      'Elimina il ruolo Famiglia',
    ]);
    expect(screen.getByTestId('role-r_ab12').textContent).toContain(
      '1 strumento libero, 1 che chiede a te · 30 messaggi al giorno · conversazioni tenute 30 giorni · 2 utenti',
    );
    expect(screen.getByTestId('role-guest').textContent).toContain('conversazioni non salvate');
  });

  it('elimina solo dopo la conferma', async () => {
    const { sent } = setup();
    await press('Elimina il ruolo Famiglia');
    fireEvent.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Annulla' }));
    expect(sent('DELETE')).toEqual([]);
    fireEvent.click(button('Elimina il ruolo Famiglia'));
    fireEvent.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Elimina' }));
    await waitFor(() => expect(screen.queryByTestId('role-r_ab12')).toBeNull());
    expect(sent('DELETE')).toHaveLength(1);
  });

  const remove = async (title = 'Famiglia') => {
    await press(`Elimina il ruolo ${title}`);
    fireEvent.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Elimina' }));
  };
  /** Le righe dell'elenco dei ruoli, nell'ordine in cui si vedono: l'id del ruolo, o il testo di una riga senza scheda. */
  const rows = () =>
    Array.from(screen.getByRole('region', { name: 'Ruoli' }).querySelectorAll(':scope > ul > li'), (li) => li.getAttribute('data-testid') ?? li.textContent);

  it('dell\'eliminazione si dice dov\'era il ruolo', async () => {
    const roles = [ADMIN, GUEST, family(), family({ id: 'r_cd34', label: 'Amici' })];
    const data = { roles };
    setup({
      roles,
      remove: () => {
        data.roles.splice(2, 1);
        return new Response(null, { status: 204 });
      },
    });
    await remove();
    expect((await screen.findByRole('status')).textContent).toBe('Ruolo «Famiglia» eliminato.');
    expect(rows()).toEqual(['role-admin', 'role-guest', 'Ruolo «Famiglia» eliminato.', 'role-r_cd34']);
  });

  it('dell\'ultimo ruolo eliminato la riga resta in fondo, e si toglie aprendo l\'editor', async () => {
    setup();
    await remove();
    await screen.findByRole('status');
    expect(rows()).toEqual(['role-admin', 'role-guest', 'Ruolo «Famiglia» eliminato.']);
    fireEvent.click(button('Nuovo ruolo'));
    fireEvent.click(button('Annulla'));
    expect(screen.queryByRole('status')).toBeNull();
  });

  it('uno già eliminato altrove si dice in parole al suo posto, e la scheda sparisce', async () => {
    const roles = [ADMIN, GUEST, family()];
    setup({
      roles,
      remove: () => {
        roles.pop();
        return jsonResponse({ detail: { code: 'not_found' } }, 404);
      },
    });
    await remove();
    expect((await screen.findByRole('alert')).textContent).toBe("Il ruolo «Famiglia» non c'era già più.");
    expect(rows()).toEqual(['role-admin', 'role-guest', "Il ruolo «Famiglia» non c'era già più."]);
  });

  it('un\'eliminazione rifiutata per altro dice il perché accanto al ruolo', async () => {
    setup({ remove: failure(500, { code: 'boom', message: 'Disco pieno.' }) });
    await remove();
    const error = await within(screen.getByTestId('role-r_ab12')).findByRole('alert');
    expect(error.textContent).toBe('Il ruolo «Famiglia» non è stato eliminato: Disco pieno.');
  });

  it('il ruolo modificato dice di essere salvato nella sua scheda', async () => {
    setup();
    await press('Modifica il ruolo Famiglia');
    save();
    const done = await within(await screen.findByTestId('role-r_ab12')).findByRole('status');
    expect(done.textContent).toBe('Ruolo «Famiglia» salvato.');
    expect(screen.getAllByRole('status')).toHaveLength(1);
  });

  it('il ruolo nuovo dice di essere salvato nella sua scheda, e la riga si porta in vista', async () => {
    const seen: string[] = [];
    Element.prototype.scrollIntoView = function (this: Element) {
      seen.push(this.textContent ?? '');
    };
    try {
      setup();
      await press('Nuovo ruolo');
      fireEvent.change(name(), { target: { value: 'Amici' } });
      save();
      const done = await within(await screen.findByTestId('role-r_new')).findByRole('status');
      expect(done.textContent).toBe('Ruolo «Amici» salvato.');
      expect(seen).toEqual(['Ruolo «Amici» salvato.']);
    } finally {
      delete (Element.prototype as Partial<Element>).scrollIntoView;
    }
  });

  it('un ruolo in uso resta, e il perché sta accanto a lui', async () => {
    setup({ remove: failure(409, { code: 'in_use' }) });
    await press('Elimina il ruolo Famiglia');
    fireEvent.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Elimina' }));
    const error = await within(screen.getByTestId('role-r_ab12')).findByRole('alert');
    expect(error.textContent).toBe('Qualcuno ha questo ruolo: dai prima un altro ruolo a quegli utenti.');
  });
});

describe('editor di un ruolo', () => {
  it('un ruolo nuovo parte dai limiti dell\'ospite, senza strumenti, e manda solo i campi del contratto', async () => {
    const { sent } = setup();
    await press('Nuovo ruolo');
    expect(document.activeElement).toBe(name());
    expect(screen.getByText('Non si salvano')).toBeTruthy();
    fireEvent.change(name(), { target: { value: ' Amici ' } });
    fireEvent.change(screen.getByLabelText('Conversazioni tenute (giorni)'), { target: { value: '7' } });
    expect(screen.queryByText('Non si salvano')).toBeNull();
    pick('Ricerca web', 'Libero');
    pick('Accendi', 'Chiede a te');
    pick('Stato della casa', 'Libero');
    pick('Stato della casa', 'No');
    save();
    expect((await screen.findByRole('status')).textContent).toBe('Ruolo «Amici» salvato.');
    expect(sent('POST')[0].body).toEqual({ label: 'Amici', tools: { web_search: 'free', casa__accendi: 'ask' }, fixed: {}, ...limits, keep_days: 7 });
    expect(screen.queryByRole('form', { name: 'Nuovo ruolo' })).toBeNull();
    await waitFor(() => expect(document.activeElement).toBe(button('Nuovo ruolo')));
  });

  it('gli strumenti stanno per servizio, «Libero» c\'è solo dove si può, e si dice cosa è riservato', async () => {
    setup();
    await press('Nuovo ruolo');
    const groups = screen.getAllByRole('group').filter((g) => ['Web', 'casa', 'video'].includes(g.getAttribute('aria-label') ?? ''));
    expect(groups.map((g) => g.getAttribute('aria-label'))).toEqual(['Web', 'casa', 'video']);
    expect(card('Accendi').getAllByRole('radio')).toHaveLength(3);
    expect(card('Cancella un video').queryByRole('radio', { name: 'Libero' })).toBeNull();
    expect(card('Cancella un video').getAllByRole('radio')).toHaveLength(2);
    expect(card('Stato della casa').getByText('Chi ha questo ruolo legge ciò che restituisce.')).toBeTruthy();
    expect(card('Accendi').queryByText(/legge ciò che restituisce/)).toBeNull();
  });

  it('uno strumento che può solo essere libero offre «No» e «Libero», e basta', async () => {
    const { sent } = setup({ tools: [tool('casa__leggi', 'Leggi', { access: ['free'] })] });
    await press('Nuovo ruolo');
    expect(card('Leggi').getAllByRole('radio').map((r) => r.parentElement!.textContent)).toEqual(['No', 'Libero']);
    fireEvent.change(name(), { target: { value: 'Amici' } });
    pick('Leggi', 'Libero');
    save();
    await waitFor(() => expect(sent('POST')).toHaveLength(1));
    expect(sent('POST')[0].body.tools).toEqual({ casa__leggi: 'free' });
  });

  it('chi chiedeva non diventa libero da solo: si deve scegliere prima di salvare', async () => {
    const { sent } = setup({
      tools: [tool('casa__leggi', 'Leggi', { access: ['free'] })],
      roles: [ADMIN, GUEST, family({ tools: { casa__leggi: 'ask' } })],
    });
    await press('Modifica il ruolo Famiglia');
    expect(chosen('Leggi')).toBeUndefined();
    expect(card('Leggi').getByText(/che ora non si può: scegli di nuovo/)).toBeTruthy();
    save();
    expect(card('Leggi').getByRole('alert').textContent).toContain('non può più chiedere a te');
    expect(sent('PUT')).toEqual([]);
    pick('Leggi', 'No');
    save();
    await waitFor(() => expect(sent('PUT')).toHaveLength(1));
    expect(sent('PUT')[0].body.tools).toEqual({});
  });

  it('«Copia» crea un ruolo nuovo con gli strumenti dell\'altro', async () => {
    const { sent } = setup();
    await press('Copia il ruolo Ospite');
    expect(name().value).toBe('Ospite (copia)');
    expect(chosen('Ricerca web')).toBe('Libero');
    save();
    await waitFor(() => expect(sent('POST')).toHaveLength(1));
    expect(sent('POST')[0].body).toEqual({ label: 'Ospite (copia)', tools: { web_search: 'free' }, fixed: {}, ...limits });
    expect(sent('PUT')).toEqual([]);
  });

  it('il nome di una copia resta entro i 40 caratteri', async () => {
    setup({ roles: [ADMIN, GUEST, family({ label: 'x'.repeat(40) })] });
    await press(/^Copia il ruolo x/);
    expect(name().value).toBe(`${'x'.repeat(32)} (copia)`);
  });

  it('uno strumento che ora non c\'è resta nel ruolo, finché non lo si toglie', async () => {
    const roles = [ADMIN, GUEST, family({ tools: { spento__leggi: 'free', spento__scrivi: 'ask', web_search: 'free' } })];
    const { sent } = setup({ roles });
    await press('Modifica il ruolo Famiglia');
    const gone = within(screen.getByRole('group', { name: 'Strumenti non disponibili ora' }));
    expect(gone.getByText('spento__leggi').textContent).toContain('non disponibile ora · Libero');
    fireEvent.click(gone.getByRole('button', { name: 'Togli spento__scrivi' }));
    save();
    await waitFor(() => expect(sent('PUT')).toHaveLength(1));
    expect(sent('PUT')[0].body.tools).toEqual({ spento__leggi: 'free', web_search: 'free' });
  });

  it('uno strumento libero che ora può solo chiedere si salva come «Chiede a te»', async () => {
    const { sent } = setup({ roles: [ADMIN, GUEST, family({ tools: { video__cancella: 'free' } })] });
    await press('Modifica il ruolo Famiglia');
    expect(chosen('Cancella un video')).toBe('Chiede a te');
    save();
    await waitFor(() => expect(sent('PUT')).toHaveLength(1));
    expect(sent('PUT')[0].body.tools).toEqual({ video__cancella: 'ask' });
  });

  it('un nome vuoto o un limite fuori misura non partono', async () => {
    const { sent } = setup();
    await press('Nuovo ruolo');
    save();
    expect(screen.getByRole('alert').textContent).toBe('Scrivi un nome.');
    fireEvent.change(name(), { target: { value: 'Amici' } });
    for (const [label, value, message] of [
      ['Messaggi al giorno', '501', 'Un numero intero da 1 a 500.'],
      ['Tempo massimo per una risposta (secondi)', '29', 'Un numero intero da 30 a 600.'],
      ['Lunghezza massima di un messaggio (caratteri)', '', 'Un numero intero da 200 a 8000.'],
      ['Lunghezza massima della risposta (unità del modello)', '256.5', 'Un numero intero da 256 a 8192.'],
      ['Conversazioni tenute (giorni)', '366', 'Un numero intero da 0 a 365.'],
    ]) {
      const field = screen.getByLabelText(label) as HTMLInputElement;
      const before = field.value;
      fireEvent.change(field, { target: { value } });
      save();
      expect(screen.getByRole('alert').textContent).toBe(message);
      expect(field.getAttribute('aria-invalid')).toBe('true');
      fireEvent.change(field, { target: { value: before } });
    }
    expect(sent('POST')).toEqual([]);
  });

  it('il nome già preso si dice accanto al nome, e ciò che si è scritto resta', async () => {
    setup({ post: failure(409, { code: 'exists' }) });
    await press('Nuovo ruolo');
    fireEvent.change(name(), { target: { value: 'Famiglia' } });
    pick('Accendi', 'Chiede a te');
    save();
    const error = await screen.findByRole('alert');
    expect(error.textContent).toBe("C'è già un ruolo con questo nome.");
    expect(name().getAttribute('aria-describedby')).toBe(error.id);
    expect(name().value).toBe('Famiglia');
    expect(chosen('Accendi')).toBe('Chiede a te');
    expect((button('Salva il ruolo') as HTMLButtonElement).disabled).toBe(false);
  });

  it('salvare un ruolo che non c\'è più si dice in parole', async () => {
    setup({ put: failure(404, { code: 'not_found' }) });
    await press('Modifica il ruolo Famiglia');
    save();
    expect((await screen.findByRole('alert')).textContent).toBe("Questo ruolo non c'è più: annulla e ricomincia.");
  });

  it('un salvataggio non riuscito per altro lo dice vicino ai pulsanti', async () => {
    setup({ put: failure(500, { message: 'Disco pieno.' }) });
    await press('Modifica il ruolo Famiglia');
    save();
    expect((await screen.findByRole('alert')).textContent).toBe('Il ruolo non è stato salvato: Disco pieno.');
    expect(screen.queryByRole('status')).toBeNull();
  });

  const many = [...TOOLS, ...Array.from({ length: 9 }, (_, i) => tool(`casa__altro_${i}`, `Altro ${i}`))];

  it('lo strumento rifiutato dal server lo dice accanto a sé, anche se la ricerca lo nascondeva', async () => {
    setup({ tools: many, post: failure(422, { code: 'bad_tool', tool: 'casa__accendi' }) });
    await press('Nuovo ruolo');
    fireEvent.change(name(), { target: { value: 'Amici' } });
    pick('Accendi', 'Libero');
    fireEvent.change(screen.getByLabelText('Cerca tra gli strumenti'), { target: { value: 'stato' } });
    save();
    await screen.findByRole('alert');
    expect(card('Accendi').getByRole('alert').textContent).toContain('non si può dare in questo modo');
    expect(screen.getAllByRole('alert')).toHaveLength(1);
  });

  it('il campo di ricerca c\'è solo con più di 12 strumenti', async () => {
    setup({ tools: many.slice(0, 12) });
    await press('Nuovo ruolo');
    expect(screen.queryByLabelText('Cerca tra gli strumenti')).toBeNull();
  });

  it('cercare nasconde gli altri senza perdere le scelte; Invio non salva ed Esc svuota', async () => {
    const { sent } = setup({ tools: many });
    await press('Nuovo ruolo');
    fireEvent.change(name(), { target: { value: 'Amici' } });
    pick('Accendi', 'Libero');
    const search = screen.getByLabelText('Cerca tra gli strumenti') as HTMLInputElement;
    fireEvent.change(search, { target: { value: 'CANCELLA' } });
    expect(screen.queryByRole('group', { name: 'Accendi' })).toBeNull();
    expect(screen.getByRole('group', { name: 'Cancella un video' })).toBeTruthy();
    // `false`: l'evento è stato fermato, quindi il modulo non si invia e la finestra non si chiude
    expect(fireEvent.keyDown(search, { key: 'Enter' })).toBe(false);
    expect(fireEvent.keyDown(search, { key: 'Escape' })).toBe(false);
    expect(search.value).toBe('');
    expect(chosen('Accendi')).toBe('Libero');
    save();
    await waitFor(() => expect(sent('POST')).toHaveLength(1));
    expect(sent('POST')[0].body.tools).toEqual({ casa__accendi: 'free' });
  });

  it('«Annulla» non salva niente e il focus torna a chi ha aperto', async () => {
    const { sent } = setup();
    await press('Modifica il ruolo Famiglia');
    fireEvent.click(button('Annulla'));
    expect(screen.queryByRole('form', { name: /Modifica il ruolo/ })).toBeNull();
    expect(document.activeElement).toBe(button('Modifica il ruolo Famiglia'));
    expect([...sent('PUT'), ...sent('POST')]).toEqual([]);
  });
});

describe('Telegram e lavoro insieme', () => {
  const box = (label: string) => screen.getByRole('checkbox', { name: label }) as HTMLInputElement;
  const TELEGRAM = 'Può usare Telegram';
  const ALONGSIDE = 'Può lavorare insieme a te';

  it('un ruolo nuovo parte senza, e le caselle scelte partono col salvataggio', async () => {
    const { sent } = setup();
    await press('Nuovo ruolo');
    expect([box(TELEGRAM).checked, box(ALONGSIDE).checked]).toEqual([false, false]);
    const hint = document.getElementById(box(ALONGSIDE).getAttribute('aria-describedby')!)!;
    expect(hint.textContent).toBe("Se il modello ha due posti. Le tue risposte rallentano un po' mentre lavora");
    fireEvent.change(name(), { target: { value: 'Amici' } });
    fireEvent.click(box(TELEGRAM));
    save();
    await waitFor(() => expect(sent('POST')).toHaveLength(1));
    expect(sent('POST')[0].body).toMatchObject({ telegram: true, alongside: false });
  });

  it('«Modifica» le mostra come sono, e si tolgono', async () => {
    const { sent } = setup({ roles: [ADMIN, GUEST, family({ telegram: true, alongside: true })] });
    await press('Modifica il ruolo Famiglia');
    expect([box(TELEGRAM).checked, box(ALONGSIDE).checked]).toEqual([true, true]);
    fireEvent.click(box(TELEGRAM));
    save();
    await waitFor(() => expect(sent('PUT')).toHaveLength(1));
    expect(sent('PUT')[0].body).toMatchObject({ telegram: false, alongside: true });
  });

  it('«Copia» le porta nel ruolo nuovo', async () => {
    const { sent } = setup({ roles: [ADMIN, GUEST, family({ telegram: true, alongside: true })] });
    await press('Copia il ruolo Famiglia');
    save();
    await waitFor(() => expect(sent('POST')).toHaveLength(1));
    expect(sent('POST')[0].body).toMatchObject({ telegram: true, alongside: true });
  });

  it.each([
    [{}, []],
    [{ telegram: true }, ['Telegram']],
    [{ alongside: true }, ['lavora insieme a te']],
    [{ telegram: true, alongside: true }, ['Telegram', 'lavora insieme a te']],
  ])('la riga del ruolo nomina solo quelle accese: %j', async (over, parts) => {
    setup({ roles: [ADMIN, GUEST, family(over)] });
    const line = (await screen.findByTestId('role-r_ab12')).textContent!;
    expect(line).toContain(['conversazioni tenute 30 giorni', ...parts, '2 utenti'].join(' · '));
  });
});

describe('argomenti legati a chi chiede (docs/users/U6_FIXED_ARGS_CONTRACT.md)', () => {
  const GAME = [
    tool('gioco__dai', 'Dai un oggetto', { server: 'gioco', text_args: ['player'] }),
    tool('gioco__sposta', 'Sposta', { server: 'gioco', text_args: ['chi', 'dove'] }),
    tool('gioco__ora', 'Che ora è', { server: 'gioco', text_args: [] }),
    tool('casa__accendi', 'Accendi'),
  ];
  const HINT = 'Chi non ha un nome di gioco non avrà questo strumento';
  const scope = (title: string) => within(card(title).getByRole('group', { name: 'Vale per' }));
  const scoped = (title: string) => (scope(title).getAllByRole('radio') as HTMLInputElement[]).find((r) => r.checked)?.parentElement?.textContent;
  const tie = (title: string, choice = 'Solo chi lo chiede') => fireEvent.click(scope(title).getByRole('radio', { name: choice }));
  const player = (over: Partial<RoleInfo> = {}) => family({ tools: { gioco__dai: 'free' }, fixed: { gioco__dai: 'player' }, ...over });
  const withRole = (role: RoleInfo, tools = GAME) => setup({ roles: [ADMIN, GUEST, role], tools });

  it('«Vale per» c\'è solo sotto uno strumento scelto che ha argomenti da legare', async () => {
    setup({ tools: GAME });
    await press('Nuovo ruolo');
    expect(screen.queryByRole('group', { name: 'Vale per' })).toBeNull();
    pick('Che ora è', 'Libero');
    pick('Accendi', 'Libero');
    expect(screen.queryByRole('group', { name: 'Vale per' })).toBeNull();
    pick('Dai un oggetto', 'Libero');
    expect(scoped('Dai un oggetto')).toBe('Chiunque');
    expect(screen.getAllByRole('group', { name: 'Vale per' })).toHaveLength(1);
    expect(screen.queryByText(HINT)).toBeNull();
  });

  it('«Solo chi lo chiede» lega l\'unico argomento, lo spiega, e «Chiunque» lo slega', async () => {
    const { sent } = setup({ tools: GAME });
    await press('Nuovo ruolo');
    fireEvent.change(name(), { target: { value: 'Amici' } });
    pick('Dai un oggetto', 'Libero');
    tie('Dai un oggetto');
    expect(scoped('Dai un oggetto')).toBe('Solo chi lo chiede');
    const radio = scope('Dai un oggetto').getByRole('radio', { name: 'Solo chi lo chiede' });
    expect(document.getElementById(radio.getAttribute('aria-describedby')!)!.textContent).toBe(HINT);
    expect(screen.queryByLabelText('Quale argomento è il suo nome di gioco')).toBeNull();
    save();
    await waitFor(() => expect(sent('POST')).toHaveLength(1));
    expect(sent('POST')[0].body.fixed).toEqual({ gioco__dai: 'player' });

    await press('Nuovo ruolo');
    fireEvent.change(name(), { target: { value: 'Altri' } });
    pick('Dai un oggetto', 'Libero');
    tie('Dai un oggetto');
    tie('Dai un oggetto', 'Chiunque');
    expect(screen.queryByText(HINT)).toBeNull();
    save();
    await waitFor(() => expect(sent('POST')).toHaveLength(2));
    expect(sent('POST')[1].body.fixed).toEqual({});
  });

  it('con più argomenti si sceglie quale', async () => {
    const { sent } = setup({ tools: GAME });
    await press('Nuovo ruolo');
    fireEvent.change(name(), { target: { value: 'Amici' } });
    pick('Sposta', 'Chiede a te');
    expect(screen.queryByLabelText('Quale argomento è il suo nome di gioco')).toBeNull();
    tie('Sposta');
    const which = card('Sposta').getByLabelText('Quale argomento è il suo nome di gioco') as HTMLSelectElement;
    expect([which.value, ...Array.from(which.options, (o) => o.value)]).toEqual(['', '', 'chi', 'dove']);
    save();
    // Non se ne sceglie uno al posto suo: legare «oggetto» invece di «giocatore» lascerebbe agire su altri
    expect(card('Sposta').getByRole('alert').textContent).toBe('Scegli quale argomento è il nome di gioco.');
    expect(sent('POST')).toHaveLength(0);
    fireEvent.change(which, { target: { value: 'dove' } });
    expect(scoped('Sposta')).toBe('Solo chi lo chiede');
    save();
    await waitFor(() => expect(sent('POST')).toHaveLength(1));
    expect(sent('POST')[0].body.fixed).toEqual({ gioco__sposta: 'dove' });
  });

  it('togliere lo strumento toglie il suo argomento, anche se poi lo si rimette', async () => {
    const { sent } = withRole(player());
    await press('Modifica il ruolo Famiglia');
    pick('Dai un oggetto', 'No');
    save();
    await waitFor(() => expect(sent('PUT')).toHaveLength(1));
    expect(sent('PUT')[0].body).toMatchObject({ tools: {}, fixed: {} });

    await press('Modifica il ruolo Famiglia');
    pick('Dai un oggetto', 'No');
    pick('Dai un oggetto', 'Libero');
    expect(scoped('Dai un oggetto')).toBe('Chiunque');
  });

  it('«Modifica» mostra ciò che è legato, e cambiare «Libero» in «Chiede a te» non lo slega', async () => {
    const { sent } = withRole(family({ tools: { gioco__sposta: 'free' }, fixed: { gioco__sposta: 'dove' } }));
    await press('Modifica il ruolo Famiglia');
    expect(scoped('Sposta')).toBe('Solo chi lo chiede');
    expect((card('Sposta').getByLabelText('Quale argomento è il suo nome di gioco') as HTMLSelectElement).value).toBe('dove');
    pick('Sposta', 'Chiede a te');
    save();
    await waitFor(() => expect(sent('PUT')).toHaveLength(1));
    expect(sent('PUT')[0].body).toMatchObject({ tools: { gioco__sposta: 'ask' }, fixed: { gioco__sposta: 'dove' } });
  });

  it('«Copia» porta gli argomenti legati nel ruolo nuovo', async () => {
    const { sent } = withRole(player());
    await press('Copia il ruolo Famiglia');
    save();
    await waitFor(() => expect(sent('POST')).toHaveLength(1));
    expect(sent('POST')[0].body.fixed).toEqual({ gioco__dai: 'player' });
  });

  it('l\'argomento di uno strumento che ora non c\'è resta, finché non si toglie lo strumento', async () => {
    const role = family({ tools: { spento__dai: 'free', spento__leggi: 'ask' }, fixed: { spento__dai: 'player', spento__leggi: 'chi' } });
    const { sent } = withRole(role);
    await press('Modifica il ruolo Famiglia');
    const gone = within(screen.getByRole('group', { name: 'Strumenti non disponibili ora' }));
    expect(gone.getByText('spento__dai').textContent).toContain('Libero · Solo chi lo chiede');
    fireEvent.click(gone.getByRole('button', { name: 'Togli spento__leggi' }));
    save();
    await waitFor(() => expect(sent('PUT')).toHaveLength(1));
    expect(sent('PUT')[0].body.fixed).toEqual({ spento__dai: 'player' });
  });

  it.each([
    ['ne ha altri', ['chi'], ['Chiunque', 'Solo chi lo chiede']],
    ['non ne ha più', [], ['Chiunque']],
  ])('un argomento che lo strumento non dichiara più (%s) non si slega da solo: si sceglie', async (_, text_args, choices) => {
    const { sent } = withRole(player(), [tool('gioco__dai', 'Dai un oggetto', { server: 'gioco', text_args })]);
    await press('Modifica il ruolo Famiglia');
    expect(scoped('Dai un oggetto')).toBeUndefined();
    expect(scope('Dai un oggetto').getAllByRole('radio').map((r) => r.parentElement!.textContent)).toEqual(choices);
    expect(card('Dai un oggetto').getByText(/«player», che ora non si può legare/)).toBeTruthy();
    save();
    expect(card('Dai un oggetto').getByRole('alert').textContent).toContain('scegli per chi vale');
    expect(card('Dai un oggetto').queryByText(/che ora non si può legare/)).toBeNull();
    expect(sent('PUT')).toEqual([]);
    tie('Dai un oggetto', 'Chiunque');
    save();
    await waitFor(() => expect(sent('PUT')).toHaveLength(1));
    expect(sent('PUT')[0].body.fixed).toEqual({});
  });

  it('il rifiuto `bad_fixed` si legge accanto allo strumento, anche se la ricerca lo nascondeva', async () => {
    const message = '«Dai un oggetto» non si può legare così.';
    const tools = [...GAME, ...Array.from({ length: 9 }, (_, i) => tool(`casa__altro_${i}`, `Altro ${i}`))];
    setup({ tools, post: failure(422, { code: 'bad_fixed', tool: 'gioco__dai', message }) });
    await press('Nuovo ruolo');
    fireEvent.change(name(), { target: { value: 'Amici' } });
    pick('Dai un oggetto', 'Libero');
    tie('Dai un oggetto');
    fireEvent.change(screen.getByLabelText('Cerca tra gli strumenti'), { target: { value: 'altro' } });
    save();
    await screen.findByRole('alert');
    expect(card('Dai un oggetto').getByRole('alert').textContent).toBe(message);
    expect(screen.getAllByRole('alert')).toHaveLength(1);
  });

  it.each([
    [{}, '30 messaggi'],
    [{ fixed: {} }, '30 messaggi'],
    [{ fixed: { gioco__dai: 'player' } }, '1 solo su chi lo chiede'],
    [{ fixed: { gioco__dai: 'player', casa__accendi: 'stanza' } }, '2 solo su chi lo chiede'],
  ])('la riga del ruolo conta gli strumenti legati: %j', async (over, next) => {
    withRole(family(over));
    const line = (await screen.findByTestId('role-r_ab12')).textContent!;
    expect(line).toContain(`1 che chiede a te · ${next}`);
    expect(line.includes('solo su chi lo chiede')).toBe(next !== '30 messaggi');
  });
});
