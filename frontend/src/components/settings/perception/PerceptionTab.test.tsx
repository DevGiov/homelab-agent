// «Ascolto e sensori»: spenta finché non si conferma, «Sempre» si conferma, gli orari con due campi, le caselle di posta.
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Mailbox, PerceptionSource } from '../../../api/perception';
import { jsonResponse, mockBackend, type RecordedRequest } from '../../../test/backend';
import { sourceName } from '../../../utils/sourceName';
import { PerceptionTab } from './PerceptionTab';
import { parseThresholds } from './thresholds';

const SOURCE: PerceptionSource = {
  source_id: 'sensore_finto',
  mode: 'on_request',
  enabled: true,
  quiet_hours: '',
  scheduled_hours: '',
  thresholds: {},
  created_at: '2026-12-20T10:00:00+00:00',
  last_seen: null,
};

const MAILBOX: Mailbox = {
  integration_id: 'email_primary',
  name: 'Email (utente@example.com)',
  enabled: false,
  folder: 'INBOX',
  include_bulk: false,
  checked_at: null,
  error: '',
  counts: { read: 0, bulk: 0, proposals: 0 },
};

interface Options {
  enabled?: boolean;
  sources?: PerceptionSource[];
  mailboxes?: Mailbox[];
  patch?: (req: RecordedRequest) => Response | undefined;
  status?: object;
}

function setup({ enabled = false, sources = [SOURCE], mailboxes = [], patch, status }: Options = {}) {
  const values: Record<string, unknown> = { enabled, retention_days: 7, alerts_per_day: 3, quiet_hours: '', mail_minutes: 15 };
  const boxes = new Map(mailboxes.map((m) => [m.integration_id, m]));
  const boxOf = (path: string) => boxes.get(decodeURIComponent(path.split('/')[4]))!;
  const settings = () => jsonResponse(Object.fromEntries(Object.entries(values).map(([key, value]) => [key, { value, source: 'default' }])));
  const backend = mockBackend(
    {
      'GET /v1/settings/perception': settings,
      'PATCH /v1/settings/perception': (req) => {
        const refused = patch?.(req);
        if (refused) return refused;
        Object.assign(values, req.body.fields);
        return settings();
      },
      'GET /v1/perception/sources': () => jsonResponse({ sources }),
      'GET /v1/perception/status': () => jsonResponse({ enabled, counts: {}, today: {}, waiting: {}, last_error: null, ...status }),
      'GET /v1/devices': () => jsonResponse([{ id: 'dev_1', name: 'Altoparlante finto', room: 'Cucina' }]),
      'GET /v1/perception/mail': () => jsonResponse({ minutes: 15, mailboxes }),
    },
    [
      [/^\/v1\/perception\/sources\//, (req) => patch?.(req) ?? jsonResponse({ ...sources.find((s) => req.path.endsWith(encodeURIComponent(s.source_id))), ...req.body })],
      [
        /^\/v1\/perception\/mail\//,
        (req) => {
          const refused = patch?.(req);
          if (refused) return refused;
          const box = boxOf(req.path);
          const next = req.method === 'POST' ? { ...box, checked_at: new Date().toISOString(), counts: { ...box.counts, read: 2 } } : { ...box, ...req.body };
          boxes.set(box.integration_id, next);
          return jsonResponse(next);
        },
      ],
    ],
  );
  const onOpenAutomations = vi.fn();
  render(<PerceptionTab onOpenAutomations={onOpenAutomations} />);
  const patches = () => backend.requests.filter((r) => r.method === 'PATCH');
  return { ...backend, patches, onOpenAutomations };
}

const master = async () => (await screen.findByRole('checkbox', { name: 'Ascolto acceso' })) as HTMLInputElement;
const dialog = () => screen.queryByRole('alertdialog');
const answer = (name: string) => fireEvent.click(within(screen.getByRole('alertdialog')).getByRole('button', { name }));
const source = async (id = 'sensore_finto') => within(await screen.findByTestId(`source-${id}`));
const write = (element: HTMLElement, value: string) => fireEvent.change(element, { target: { value } });

afterEach(cleanup);

describe('accendere e spegnere', () => {
  it('accendendo chiede prima, e annullando resta spenta', async () => {
    const { patches } = setup();
    const toggle = await master();
    expect(toggle.checked).toBe(false);
    fireEvent.click(toggle);
    const text = dialog()!.textContent;
    expect(text).toContain('solo il modello locale');
    expect(text).toContain("L'audio non si conserva mai");
    expect(text).toContain('dopo 7 giorni');
    expect(text).toContain('senza il tuo sì');
    expect(text).toContain('Chi viene registrato dovrebbe saperlo');
    answer('Annulla');
    await waitFor(() => expect(dialog()).toBeNull());
    expect(patches()).toHaveLength(0);
    expect(toggle.checked).toBe(false);
  });

  it('confermando si accende', async () => {
    const { patches } = setup();
    fireEvent.click(await master());
    answer('Accendi');
    await waitFor(() => expect(patches()[0]?.body).toEqual({ fields: { enabled: true } }));
    await waitFor(async () => expect((await master()).checked).toBe(true));
  });

  it('spegnendo non chiede niente', async () => {
    const { patches } = setup({ enabled: true });
    fireEvent.click(await master());
    expect(dialog()).toBeNull();
    await waitFor(() => expect(patches()[0]?.body).toEqual({ fields: { enabled: false } }));
  });
});

describe('impostazioni', () => {
  const days = async () => (await screen.findByLabelText('Giorni per cui resta il testo')) as HTMLInputElement;

  it('partono solo i campi cambiati, e gli orari possono passare la mezzanotte', async () => {
    const { patches } = setup();
    write(await days(), '10');
    const quiet = within(screen.getByRole('group', { name: 'Orari senza interruzioni' }));
    write(quiet.getByLabelText('Dalle'), '22:00');
    write(quiet.getByLabelText('Alle'), '07:00');
    expect(quiet.getByText('Fino alle 07:00 del giorno dopo.')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Salva' }));
    await waitFor(() => expect(patches().map((r) => r.body)).toEqual([{ fields: { retention_days: 10 } }, { fields: { quiet_hours: '22:00-07:00' } }]));
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Salva' })).toBeNull());
  });

  it('un orario a metà non si manda', async () => {
    const { patches } = setup();
    await days();
    const quiet = within(screen.getByRole('group', { name: 'Orari senza interruzioni' }));
    write(quiet.getByLabelText('Dalle'), '22:00');
    fireEvent.click(screen.getByRole('button', { name: 'Salva' }));
    expect((await quiet.findByRole('alert')).textContent).toContain('sia l’ora di inizio sia quella di fine');
    expect(patches()).toHaveLength(0);
  });

  it('l\'errore del server sta accanto al suo campo, e gli altri si salvano', async () => {
    const { patches } = setup({
      patch: (req) =>
        'retention_days' in req.body.fields
          ? jsonResponse({ detail: { code: 'invalid', message: 'Troppi giorni finti.' } }, 422)
          : undefined,
    });
    const input = await days();
    write(input, '900');
    write(screen.getByLabelText('Avvisi al giorno che possono interrompere'), '5');
    fireEvent.click(screen.getByRole('button', { name: 'Salva' }));
    const error = await screen.findByText('Troppi giorni finti.');
    expect(error.closest('div')!.contains(input)).toBe(true);
    await waitFor(() => expect(patches()).toHaveLength(2));
    expect(input.value).toBe('900');
    expect((screen.getByLabelText('Avvisi al giorno che possono interrompere') as HTMLInputElement).value).toBe('5');
  });

  it('un numero vuoto non diventa zero', async () => {
    const { patches } = setup();
    await days();
    write(screen.getByLabelText('Avvisi al giorno che possono interrompere'), '');
    fireEvent.click(screen.getByRole('button', { name: 'Salva' }));
    expect(await screen.findByText('Scrivi un numero.')).toBeTruthy();
    expect(patches()).toHaveLength(0);
  });
});

describe('fonti', () => {
  it('nome e stanza dal dispositivo, anche per una sua parte', async () => {
    setup({ sources: [{ ...SOURCE, source_id: 'dev_1:micro', last_seen: new Date(Date.now() - 180_000).toISOString() }] });
    const scope = await source('dev_1:micro');
    await waitFor(() => expect(scope.getByText('Altoparlante finto (micro) · Cucina')).toBeTruthy());
    expect(scope.getByText('Ultimo invio 3 minuti fa')).toBeTruthy();
  });

  it('il nome di una fonte', () => {
    const devices = [{ id: 'dev_1', name: 'Orologio', room: '' }] as never;
    expect(sourceName('dev_1', devices)).toBe('Orologio');
    expect(sourceName('dev_10', devices)).toBe('dev_10');
    expect(sourceName('altro', devices)).toBe('altro');
  });

  it('«Sempre» chiede prima, col nome della fonte, e annullando non cambia', async () => {
    const { patches } = setup();
    const scope = await source();
    const mode = scope.getByLabelText('Quando ascolta') as HTMLSelectElement;
    write(mode, 'continuous');
    expect(dialog()!.textContent).toContain('«sensore_finto»');
    expect(dialog()!.textContent).toContain('altre persone');
    answer('Annulla');
    await waitFor(() => expect(dialog()).toBeNull());
    expect(patches()).toHaveLength(0);
    expect(mode.value).toBe('on_request');

    write(mode, 'continuous');
    answer('Ascolta sempre');
    await waitFor(() => expect(patches()[0]?.body).toEqual({ mode: 'continuous' }));
    await waitFor(() => expect(mode.value).toBe('continuous'));
  });

  it('«A orari» non chiede, e ha i suoi due campi', async () => {
    const { patches } = setup();
    const scope = await source();
    expect(scope.queryByRole('group', { name: 'Orari di ascolto' })).toBeNull();
    write(scope.getByLabelText('Quando ascolta'), 'scheduled');
    expect(dialog()).toBeNull();
    const group = within(await scope.findByRole('group', { name: 'Orari di ascolto' }));
    write(group.getByLabelText('Dalle'), '23:30');
    write(group.getByLabelText('Alle'), '01:00');
    fireEvent.click(scope.getByRole('button', { name: /^Salva gli orari: Orari di ascolto/ }));
    await waitFor(() => expect(patches().at(-1)!.body).toEqual({ scheduled_hours: '23:30-01:00' }));
    await waitFor(() => expect(scope.queryByRole('button', { name: /^Salva gli orari/ })).toBeNull());
  });

  it('«Togli» manda un orario vuoto', async () => {
    const { patches } = setup({ sources: [{ ...SOURCE, quiet_hours: '22:00-07:00' }] });
    const scope = await source();
    fireEvent.click(scope.getByRole('button', { name: 'Togli gli orari: Orari di silenzio' }));
    fireEvent.click(scope.getByRole('button', { name: /^Salva gli orari/ }));
    await waitFor(() => expect(patches()[0]?.body).toEqual({ quiet_hours: '' }));
  });

  it('l\'interruttore cambia solo «enabled»', async () => {
    const { patches } = setup();
    await source();
    fireEvent.click(screen.getByRole('checkbox', { name: 'Accesa: sensore_finto' }));
    await waitFor(() => expect(patches()[0]?.body).toEqual({ enabled: false }));
  });

  it('le soglie si cambiano e si aggiungono, e partono tutte', async () => {
    const { patches } = setup({ sources: [{ ...SOURCE, thresholds: { temperatura: { min: 16, max: 27.5, change: null } } }] });
    const scope = await source();
    const measure = within(scope.getByRole('group', { name: 'temperatura', hidden: true }));
    expect((measure.getByLabelText('Sopra') as HTMLInputElement).value).toBe('27,5');
    write(measure.getByLabelText('Cambio di almeno'), '0,5');
    write(scope.getByLabelText("Nome di un'altra misura"), 'umidita');
    fireEvent.click(scope.getByRole('button', { name: 'Aggiungi', hidden: true }));
    write(within(scope.getByRole('group', { name: 'umidita', hidden: true })).getByLabelText('Sopra'), '70');
    fireEvent.click(scope.getByRole('button', { name: 'Salva le soglie di sensore_finto', hidden: true }));
    await waitFor(() =>
      expect(patches()[0]?.body).toEqual({
        thresholds: { temperatura: { min: 16, max: 27.5, change: 0.5 }, umidita: { min: null, max: 70, change: null } },
      }),
    );
  });

  it('soglie che non sono numeri, e un cambio a zero, non partono', () => {
    expect(parseThresholds({ t: { min: 'caldo', max: '', change: '' } })).toContain('non è un numero');
    expect(parseThresholds({ t: { min: '', max: '', change: '0' } })).toContain('più di zero');
    expect(parseThresholds({ t: { min: '-3', max: '', change: '' } })).toEqual({ t: { min: -3, max: null, change: null } });
  });
});

describe('stato', () => {
  it('oggi e in tutto a parole, chiavi sconosciute ignorate, mancanti a zero', async () => {
    setup({
      status: {
        today: { received: 4, rules_discarded: 1, gate_discarded: 2, passed: 1, nuova_chiave: 99 },
        counts: { received: 40, proposals_created: 6 },
        waiting: { observations: 2, proposals: 1 },
        last_error: { stage: 'extract', error: 'ConnectionError', at: new Date(Date.now() - 3_600_000).toISOString() },
      },
    });
    const table = await screen.findByRole('table');
    const rows = within(table).getAllByRole('row').slice(1).map((row) => [...row.children].map((c) => c.textContent).join(' '));
    expect(rows).toEqual(['Ricevute 4 40', 'Scartate 3 0', 'Tenute 1 0', 'Proposte 0 6']);
    expect(screen.getByText(/^In attesa:/).textContent).toBe(
      'In attesa: 2 da controllare, 0 discorsi ancora aperti, 0 discorsi da leggere, 1 proposta da decidere.',
    );
    expect(screen.getByText(/Ultimo problema 1 ora fa, mentre preparava le proposte \(ConnectionError\)/)).toBeTruthy();
    expect(document.body.textContent).not.toContain('99');
  });

  it('le osservazioni con un\'ora sbagliata hanno una riga solo se il server le conta', async () => {
    setup({ status: { today: {}, counts: { out_of_time: 3 } } });
    const table = await screen.findByRole('table');
    const row = within(table).getByRole('row', { name: /ora sbagliata/ });
    expect([...row.children].map((c) => c.textContent)).toEqual(['Con un’ora sbagliata', '0', '3']);
  });
});

describe('posta', () => {
  const card = async (id = 'email_primary') => within(await screen.findByTestId(`mailbox-${id}`));
  const read = async () => (await card()).getByRole('checkbox', { name: 'Leggi: Email (utente@example.com)' }) as HTMLInputElement;
  const mailPatches = (patches: () => RecordedRequest[]) => patches().filter((r) => r.path.startsWith('/v1/perception/mail/'));

  it('senza caselle porta ad aggiungerne una', async () => {
    const { onOpenAutomations } = setup();
    fireEvent.click(await screen.findByRole('button', { name: 'Apri Automazioni' }));
    expect(onOpenAutomations).toHaveBeenCalledOnce();
  });

  it('una casella parte spenta, senza «Controlla adesso», e si accende', async () => {
    const { patches } = setup({ enabled: true, mailboxes: [MAILBOX] });
    const toggle = await read();
    expect(toggle.checked).toBe(false);
    expect((await card()).getByText('Non è ancora stata letta')).toBeTruthy();
    expect((await card()).queryByRole('button', { name: 'Controlla adesso' })).toBeNull();

    fireEvent.click(toggle);
    await waitFor(() => expect(mailPatches(patches).map((r) => r.body)).toEqual([{ enabled: true }]));
    await waitFor(async () => expect((await read()).checked).toBe(true));
  });

  it('se non si collega resta spenta e dice perché', async () => {
    setup({
      enabled: true,
      mailboxes: [MAILBOX],
      patch: (req) =>
        req.path.startsWith('/v1/perception/mail/')
          ? jsonResponse({ detail: { code: 'mail_unreachable', message: 'Accesso finto rifiutato.' } }, 409)
          : undefined,
    });
    fireEvent.click(await read());
    expect((await (await card()).findByRole('alert')).textContent).toBe('Accesso finto rifiutato.');
    expect((await read()).checked).toBe(false);
  });

  it('salva la cartella e l’invio massivo, ciascuno da solo', async () => {
    const { patches } = setup({ enabled: true, mailboxes: [MAILBOX] });
    const scope = await card();
    expect(scope.queryByRole('button', { name: 'Salva la cartella' })).toBeNull();
    write(scope.getByLabelText('Cartella'), 'Lavoro');
    fireEvent.click(scope.getByRole('button', { name: 'Salva la cartella' }));
    await waitFor(() => expect(scope.queryByRole('button', { name: 'Salva la cartella' })).toBeNull());
    fireEvent.click(scope.getByRole('checkbox', { name: 'Leggi anche newsletter e invii massivi' }));
    await waitFor(() => expect(mailPatches(patches).map((r) => r.body)).toEqual([{ folder: 'Lavoro' }, { include_bulk: true }]));
    expect((scope.getByLabelText('Cartella') as HTMLInputElement).value).toBe('Lavoro');
  });

  it('«Controlla adesso» legge la casella e aggiorna i conteggi', async () => {
    const { requests } = setup({ enabled: true, mailboxes: [{ ...MAILBOX, enabled: true }] });
    const scope = await card();
    fireEvent.click(scope.getByRole('button', { name: 'Controlla adesso' }));
    expect(await scope.findByText('Messaggi letti: 2 · invii massivi saltati: 0 · proposte: 0')).toBeTruthy();
    expect(scope.getByText('Ultima lettura adesso')).toBeTruthy();
    expect(requests.filter((r) => r.method === 'POST').map((r) => r.path)).toEqual(['/v1/perception/mail/email_primary/check']);
  });

  it('a percezione spenta non si controlla, e l’errore dell’ultima lettura si vede', async () => {
    setup({ mailboxes: [{ ...MAILBOX, enabled: true, error: 'La cartella finta non esiste.' }] });
    const scope = await card();
    expect((scope.getByRole('button', { name: 'Controlla adesso' }) as HTMLButtonElement).disabled).toBe(true);
    expect(scope.getByRole('alert').textContent).toBe('Ultima lettura non riuscita: La cartella finta non esiste.');
    expect(screen.getByText(/Con l’ascolto spento non si legge niente/)).toBeTruthy();
  });

  it('le caselle non compaiono fra le fonti che ascoltano', async () => {
    setup({ sources: [SOURCE, { ...SOURCE, source_id: 'mail:email_primary' }], mailboxes: [MAILBOX] });
    await source();
    expect(screen.queryByTestId('source-mail:email_primary')).toBeNull();
  });

  it('ogni quanti minuti si guarda la posta si cambia con le altre impostazioni', async () => {
    const { patches } = setup();
    write(await screen.findByLabelText('Ogni quanti minuti guardare la posta'), '30');
    fireEvent.click(screen.getByRole('button', { name: 'Salva' }));
    await waitFor(() => expect(patches().map((r) => r.body)).toEqual([{ fields: { mail_minutes: 30 } }]));
  });
});
