// «Casa e servizi»: l'elenco per stanze, i livelli mandati al server e cosa succede quando il server dice di no.
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Connector, Thing, ThingsView } from '../../../api/connectors';
import { jsonResponse, mockBackend, type RecordedRequest } from '../../../test/backend';
import { HomeTab } from './HomeTab';

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const ON_OFF = [
  { id: 'turn_on', label: 'Accendi', value: null },
  { id: 'turn_off', label: 'Spegni', value: null },
];

function thing(id: string, name: string, area: string | null, over: Partial<Thing> = {}): Thing {
  return {
    id, name, area, kind: 'light', kind_label: 'luce', state: 'off', available: true, actions: ON_OFF, proposed: 'free',
    setting: null, effective_level: null, members: [], opaque: false, status: 'off', renamed_from: null, ...over,
  };
}

const on = (level: 'free' | 'confirm' | 'private' | 'protected', over: Partial<Thing> = {}): Partial<Thing> => ({
  setting: { level, actions: level === 'private' ? [] : ['turn_on', 'turn_off'], origin: 'user' },
  effective_level: level,
  status: 'ok',
  ...over,
});

const HOUSE: Thing[] = [
  thing('light.banco', 'Banco', 'Cucina'),
  thing('switch.forno', 'Forno', 'Cucina', { kind_label: 'presa o relè', proposed: 'confirm' }),
  thing('light.lampada', 'Lampada', 'Salotto', on('free', { state: 'on' })),
  thing('light.corridoio', 'Corridoio', null),
  thing('lock.portone', 'Portone', 'Atrio', {
    kind_label: 'serratura', proposed: 'protected', state: 'locked',
    actions: [{ id: 'lock', label: 'Chiudi a chiave', value: null }, { id: 'unlock', label: 'Sblocca', value: null }],
  }),
];

let connectorSeq = 0;

interface Setup {
  things?: Thing[];
  view?: Partial<ThingsView>;
  connector?: Partial<Connector>;
  put?: (r: RecordedRequest) => Response | Promise<Response>;
  test?: unknown;
}

/** Il server finto tiene la tabella e la aggiorna a ogni PUT riuscita. Ogni prova ha il suo connettore: le code sono per id. */
function setup({ things = HOUSE, view = {}, connector = {}, put, test }: Setup = {}) {
  const id = `finto${++connectorSeq}`;
  const state: ThingsView = { reachable: true, error: null, resources: things, ...view };
  const accept = (r: RecordedRequest): Response => {
    for (const change of r.body.changes) {
      // Come il server: una riga che il servizio non ha, tolta dalla tabella, non c'è più
      const gone = (t: Thing) => t.id === change.id && change.level === null && (t.status === 'missing' || t.status === 'unknown');
      state.resources = state.resources.filter((t) => !gone(t));
      state.resources = state.resources.map((t) =>
        t.id !== change.id ? t : change.level === null
          ? { ...t, setting: null, effective_level: null, status: 'off' }
          : { ...t, setting: { level: change.level, actions: change.actions ?? t.actions.map((a) => a.id), origin: 'user' }, effective_level: change.level, status: 'ok', renamed_from: null },
      );
    }
    return jsonResponse(state);
  };
  const onOpenAutomations = vi.fn();
  const backend = mockBackend({
    'GET /v1/connectors': () => jsonResponse([{ id, name: 'Casa finta', integration: 'home_assistant', configured: true, things: 1, ...connector }]),
    [`GET /v1/connectors/${id}/things`]: () => jsonResponse(state),
    [`PUT /v1/connectors/${id}/things`]: put ?? accept,
    [`POST /v1/connectors/${id}/test`]: () => jsonResponse(test),
  });
  const rendered = render(<HomeTab onOpenAutomations={onOpenAutomations} />);
  const puts = () => backend.requests.filter((r) => r.method === 'PUT');
  return { ...backend, ...rendered, id, state, accept, puts, onOpenAutomations };
}

const level = (name: string) => screen.getByRole('combobox', { name: `Livello di ${name}` }) as HTMLSelectElement;
const use = (name: string) => screen.getByRole('checkbox', { name: `Usa ${name}` }) as HTMLInputElement;
const choose = (name: string, value: string) => fireEvent.change(level(name), { target: { value } });
const loaded = () => screen.findByRole('combobox', { name: 'Livello di Banco (Cucina)' });
const names = () => screen.queryAllByRole('combobox').map((s) => s.getAttribute('aria-label')!.replace('Livello di ', ''));
const areas = () => screen.getAllByRole('heading', { level: 4 }).map((h) => h.textContent);
const openDetails = (name: string) => fireEvent.click(screen.getByRole('button', { name: `Dettagli di ${name}` }));
const search = (text: string) => fireEvent.change(screen.getByRole('searchbox', { name: 'Cerca tra le cose' }), { target: { value: text } });

function deferred() {
  let resolve!: (r: Response) => void;
  const promise = new Promise<Response>((r) => (resolve = r));
  return { promise, resolve };
}

describe('elenco delle cose', () => {
  it('per stanza in ordine alfabetico, «Senza area» in fondo', async () => {
    setup();
    await loaded();
    expect(areas()).toEqual(['Atrio(1)', 'Cucina(2)', 'Salotto(1)', 'Senza area(1)']);
  });

  it('la ricerca guarda nome, stanza e tipo', async () => {
    setup();
    await loaded();
    search('forno');
    await waitFor(() => expect(names()).toEqual(['Forno (Cucina)']));
    search('cucina presa');
    await waitFor(() => expect(names()).toEqual(['Forno (Cucina)']));
    search('serratura');
    await waitFor(() => expect(names()).toEqual(['Portone (Atrio)']));
    search('niente del genere');
    await screen.findByText('Nessuna cosa corrisponde.');
  });

  it('i filtri «Accese per l\'agente» e «Da controllare»', async () => {
    setup({
      things: [
        ...HOUSE,
        thing('light.strana', 'Strana', 'Cucina', on('free', { status: 'changed' })),
        thing('light.persa', 'Persa', 'Cucina', on('free', { status: 'missing', actions: [] })),
        thing('light.nuova', 'Nuova', 'Cucina', { renamed_from: 'light.persa' }),
        thing('light.gruppo', 'Gruppo', 'Cucina', on('free', { effective_level: 'protected', members: ['Portone'] })),
      ],
    });
    await loaded();
    fireEvent.click(screen.getByRole('button', { name: "Accese per l'agente" }));
    await waitFor(() => expect(names()).toEqual(['Strana (Cucina)', 'Persa (Cucina)', 'Gruppo (Cucina)', 'Lampada (Salotto)']));
    fireEvent.click(screen.getByRole('button', { name: 'Da controllare' }));
    await waitFor(() => expect(names()).toEqual(['Strana (Cucina)', 'Persa (Cucina)', 'Nuova (Cucina)', 'Gruppo (Cucina)']));
    openDetails('Gruppo (Cucina)');
    expect(screen.getByText(/ma vale come «Protetta»/).textContent).toContain('agisce anche su altre cose');
    expect(screen.getByText('Agisce anche su: Portone')).toBeTruthy();
  });

  it('una stanza si chiude, e cercando si riapre', async () => {
    setup();
    await loaded();
    const kitchen = screen.getByRole('button', { name: /^Cucina/ });
    fireEvent.click(kitchen);
    expect(kitchen.getAttribute('aria-expanded')).toBe('false');
    expect(names()).not.toContain('Banco (Cucina)');
    search('banco');
    await waitFor(() => expect(names()).toEqual(['Banco (Cucina)']));
  });

  it('il livello consigliato è segnato, e lo stato si legge a parole', async () => {
    setup();
    await loaded();
    const options = [...level('Forno (Cucina)').options].map((o) => o.textContent);
    expect(options).toEqual(['Spenta', 'Libera', 'Con conferma (consigliato)', 'Privata', 'Protetta']);
    expect(screen.getByTestId('thing-lock.portone').textContent).toContain('chiuso a chiave');
  });

  it('le azioni si scelgono nei dettagli, con i limiti del valore', async () => {
    const climate = thing('climate.sala', 'Clima', 'Salotto', {
      proposed: 'confirm',
      actions: [...ON_OFF, { id: 'set_temperature', label: 'Imposta la temperatura', value: { type: 'number', min: 16, max: 30, unit: '°' } }],
      setting: { level: 'confirm', actions: ['turn_on', 'turn_off'], origin: 'proposed' },
      effective_level: 'confirm',
      status: 'ok',
    });
    const { puts } = setup({ things: [...HOUSE, climate] });
    await loaded();
    openDetails('Clima (Salotto)');
    const temperature = screen.getByRole('checkbox', { name: /^Imposta la temperatura\s*\(da 16 a 30 °\)$/ }) as HTMLInputElement;
    expect(temperature.checked).toBe(false);
    fireEvent.click(temperature);
    await waitFor(() => expect(puts()).toHaveLength(1));
    expect(puts()[0].body).toEqual({ changes: [{ id: 'climate.sala', level: 'confirm', actions: ['turn_on', 'turn_off', 'set_temperature'] }] });
    await waitFor(() => expect(temperature.checked).toBe(true));
    // Cambiando livello le azioni scelte restano
    fireEvent.click(temperature);
    await waitFor(() => expect(puts()).toHaveLength(2));
    choose('Clima (Salotto)', 'protected');
    await waitFor(() => expect(puts()).toHaveLength(3));
    expect(puts()[2].body.changes).toEqual([{ id: 'climate.sala', level: 'protected', actions: ['turn_on', 'turn_off'] }]);
  });
});

describe('modifiche', () => {
  it('accendendo parte dal livello consigliato; spegnendo la toglie dalla tabella', async () => {
    const { puts } = setup();
    await loaded();
    fireEvent.click(use('Forno (Cucina)'));
    await waitFor(() => expect(puts()).toHaveLength(1));
    expect(puts()[0].body).toEqual({ changes: [{ id: 'switch.forno', level: 'confirm' }] });
    expect(level('Forno (Cucina)').value).toBe('confirm');
    fireEvent.click(use('Forno (Cucina)'));
    await waitFor(() => expect(puts()).toHaveLength(2));
    expect(puts()[1].body).toEqual({ changes: [{ id: 'switch.forno', level: null }] });
    await waitFor(() => expect(level('Forno (Cucina)').value).toBe(''));
  });

  const needsConfirmation = (accept: (r: RecordedRequest) => Response) => (r: RecordedRequest) =>
    r.body.confirm ? accept(r) : jsonResponse({ detail: { code: 'confirm_required', message: 'x', ids: ['lock.portone'] } }, 409);

  it('409: la conferma nomina la cosa; annullando la riga resta com\'era e non si rimanda', async () => {
    let accept!: (r: RecordedRequest) => Response;
    const house = setup({ put: (r) => needsConfirmation(accept)(r) });
    accept = house.accept;
    await loaded();
    choose('Portone (Atrio)', 'free');
    const dialog = await screen.findByRole('alertdialog');
    expect(dialog.textContent).toContain('«Portone» (Atrio), serratura, è consigliata «Protetta»');
    expect(dialog.textContent).toContain('senza chiedere conferma');
    expect(dialog.textContent).toContain('Chiudi a chiave, Sblocca');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Annulla' }));
    await waitFor(() => expect(level('Portone (Atrio)').value).toBe(''));
    expect(house.puts()).toHaveLength(1);
  });

  it('409: confermando si rimanda la stessa modifica con confirm', async () => {
    let accept!: (r: RecordedRequest) => Response;
    const house = setup({ put: (r) => needsConfirmation(accept)(r) });
    accept = house.accept;
    await loaded();
    choose('Portone (Atrio)', 'confirm');
    fireEvent.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Conferma' }));
    await waitFor(() => expect(house.puts()).toHaveLength(2));
    expect(house.puts()[0].body).toEqual({ changes: [{ id: 'lock.portone', level: 'confirm' }] });
    expect(house.puts()[1].body).toEqual({ changes: [{ id: 'lock.portone', level: 'confirm' }], confirm: true });
    await waitFor(() => expect(level('Portone (Atrio)').value).toBe('confirm'));
  });

  it('un salvataggio fallito torna indietro e dice perché', async () => {
    const pending = deferred();
    setup({ put: () => pending.promise });
    await loaded();
    choose('Banco (Cucina)', 'free');
    // Subito si vede la scelta
    expect(level('Banco (Cucina)').value).toBe('free');
    await act(async () => pending.resolve(jsonResponse({ detail: { code: 'unreachable', message: 'La casa finta non risponde.' } }, 502)));
    await waitFor(() => expect(level('Banco (Cucina)').value).toBe(''));
    expect(screen.getByRole('alert').textContent).toBe('Non salvato. La casa finta non risponde.');
  });

  it('due modifiche di fila vanno una dopo l\'altra, e resta la risposta dell\'ultima', async () => {
    const answers = [deferred(), deferred()];
    let calls = 0;
    const house = setup({ put: () => answers[calls++].promise });
    await loaded();
    choose('Banco (Cucina)', 'free');
    choose('Forno (Cucina)', 'confirm');
    await waitFor(() => expect(house.puts()).toHaveLength(1));
    await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
    expect(house.puts()).toHaveLength(1);
    // La prima risposta non conosce ancora la seconda modifica, che resta a schermo
    const first = house.accept(house.puts()[0]);
    await act(async () => answers[0].resolve(first));
    await waitFor(() => expect(house.puts()).toHaveLength(2));
    expect(level('Forno (Cucina)').value).toBe('confirm');
    expect(house.puts()[1].body.changes).toEqual([{ id: 'switch.forno', level: 'confirm' }]);
    const second = house.accept(house.puts()[1]);
    await act(async () => answers[1].resolve(second));
    expect(level('Banco (Cucina)').value).toBe('free');
    expect(level('Forno (Cucina)').value).toBe('confirm');
  });

  it('richiudendo e riaprendo, la lettura aspetta il salvataggio in viaggio', async () => {
    const pending = deferred();
    const house = setup({ put: () => pending.promise });
    await loaded();
    choose('Banco (Cucina)', 'free');
    await waitFor(() => expect(house.puts()).toHaveLength(1));
    const reads = () => house.requests.filter((r) => r.method === 'GET' && r.path.endsWith('/things')).length;
    house.unmount();
    render(<HomeTab onOpenAutomations={() => {}} />);
    await screen.findByRole('heading', { level: 3, name: 'Casa finta' });
    await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
    expect(reads()).toBe(1);
    const saved = house.accept(house.puts()[0]);
    await act(async () => pending.resolve(saved));
    await loaded();
    expect(reads()).toBe(2);
    expect(level('Banco (Cucina)').value).toBe('free');
  });

  it('«Accendi le consigliate» manda in una volta solo le spente consigliate «Libera», dopo aver detto quali', async () => {
    const house = setup({
      things: [
        thing('light.a', 'Faretto', 'Cucina'),
        thing('light.b', 'Banco', 'Cucina'),
        thing('light.c', 'Accesa', 'Cucina', on('free')),
        thing('light.d', 'Rinominata', 'Cucina', { renamed_from: 'light.z' }),
        thing('switch.forno', 'Forno', 'Cucina', { proposed: 'confirm' }),
        thing('camera.c', 'Telecamera', 'Cucina', { proposed: 'private', actions: [] }),
        thing('lock.p', 'Portone', 'Cucina', { proposed: 'protected' }),
        thing('light.e', 'Altrove', 'Salotto'),
      ],
    });
    await loaded();
    const kitchen = () => within(screen.getByRole('region', { name: 'Cucina' }));
    fireEvent.click(kitchen().getByRole('button', { name: 'Accendi le consigliate (2)' }));
    const dialog = await screen.findByRole('alertdialog');
    expect(dialog.textContent).toContain('• Faretto\n• Banco');
    expect(dialog.textContent).not.toMatch(/Forno|Telecamera|Portone|Rinominata|Accesa|Altrove/);
    fireEvent.click(within(dialog).getByRole('button', { name: 'Annulla' }));
    expect(house.puts()).toHaveLength(0);
    fireEvent.click(kitchen().getByRole('button', { name: 'Accendi le consigliate (2)' }));
    fireEvent.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Accendi' }));
    await waitFor(() => expect(house.puts()).toHaveLength(1));
    expect(house.puts()[0].body).toEqual({ changes: [{ id: 'light.a', level: 'free' }, { id: 'light.b', level: 'free' }] });
    await waitFor(() => expect(kitchen().queryByRole('button', { name: /Accendi le consigliate/ })).toBeNull());
  });

  it('con il servizio spento lo dice, e le cose si possono solo spegnere', async () => {
    const house = setup({
      things: [thing('light.lampada', 'Lampada', 'Salotto', on('free', { status: 'unknown', state: null, actions: [], kind_label: null }))],
      view: { reachable: false, error: 'Il servizio finto non risponde.' },
    });
    const select = (await screen.findByRole('combobox', { name: 'Livello di Lampada (Salotto)' })) as HTMLSelectElement;
    expect(screen.getByRole('alert').textContent).toContain('Il servizio finto non risponde.');
    expect([...select.options].filter((o) => !o.disabled).map((o) => o.textContent)).toEqual(['Spenta']);
    fireEvent.click(use('Lampada (Salotto)'));
    await waitFor(() => expect(house.puts()[0]?.body).toEqual({ changes: [{ id: 'light.lampada', level: null }] }));
    await waitFor(() => expect(screen.queryByRole('combobox')).toBeNull());
  });

  it('una cosa rinominata riporta le regole sul nuovo id e toglie la vecchia riga, in una modifica sola', async () => {
    const house = setup({
      things: [
        thing('light.nuova', 'Nuova', 'Cucina', { renamed_from: 'light.vecchia', actions: [ON_OFF[0]] }),
        thing('light.vecchia', 'Vecchia', 'Cucina', on('confirm', { status: 'missing', actions: [] })),
        thing('light.banco', 'Banco', 'Cucina'),
      ],
    });
    await loaded();
    openDetails('Nuova (Cucina)');
    expect(screen.getByText(/Prima si chiamava «Vecchia»/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Riporta le regole di prima' }));
    await waitFor(() => expect(house.puts()).toHaveLength(1));
    expect(house.puts()[0].body).toEqual({
      changes: [{ id: 'light.nuova', level: 'confirm', actions: ['turn_on'] }, { id: 'light.vecchia', level: null }],
    });
  });

  it('una cosa cambiata si può accettare com\'è adesso', async () => {
    const house = setup({ things: [thing('light.banco', 'Banco', 'Cucina', on('confirm', { status: 'changed', actions: [ON_OFF[1]] }))] });
    await loaded();
    openDetails('Banco (Cucina)');
    fireEvent.click(screen.getByRole('button', { name: 'Va bene così' }));
    await waitFor(() => expect(house.puts()[0]?.body).toEqual({ changes: [{ id: 'light.banco', level: 'confirm', actions: ['turn_off'] }] }));
  });
});

describe('servizi', () => {
  it('non configurato: dice cosa manca e dove, e non legge le cose', async () => {
    const house = setup({ connector: { configured: false, things: 0 } });
    await screen.findByText(/mancano l'indirizzo e il token/);
    expect(screen.queryByRole('button', { name: 'Prova' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Apri le automazioni' }));
    expect(house.onOpenAutomations).toHaveBeenCalledTimes(1);
    expect(house.requests.map((r) => r.path)).toEqual(['/v1/connectors']);
  });

  it.each([
    [{ ok: true, error: null, resources: 12, areas: 1, latency_ms: 40 }, 'Risponde: 12 cose in 1 stanza, in 40 ms.'],
    [{ ok: false, error: 'Il token non è valido.', resources: 0, areas: 0, latency_ms: 3 }, 'Il token non è valido.'],
  ])('«Prova» dice l\'esito in una riga', async (result, text) => {
    setup({ test: result });
    await loaded();
    fireEvent.click(screen.getByRole('button', { name: 'Prova' }));
    await waitFor(() => expect(screen.getByRole('status').textContent).toBe(text));
  });
});
