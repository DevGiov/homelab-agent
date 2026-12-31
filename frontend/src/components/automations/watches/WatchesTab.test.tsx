import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { Watch } from '../../../api/watches';
import { jsonResponse, mockBackend } from '../../../test/backend';
import { AutomationsView } from '../AutomationsView';
import { everyChoices, everyText, expiresSoon, lastCheckText, nextCheckText } from './watchText';
import { WATCHES_REFRESH_MS, WatchesTab } from './WatchesTab';

const BASE = '/v1/automations/watches';
const NOW = new Date('2027-01-10T12:00:00Z');

const watch = (changes: Partial<Watch> = {}): Watch => ({
  id: 'wch_1',
  what: 'Portatile sotto 200 euro',
  rule: 'price sotto 200',
  field: 'price',
  tool: 'scout__shop_search',
  args: { query: 'portatile' },
  status: 'active',
  reason: '',
  every_minutes: 480,
  min_minutes: 180,
  created_at: '2027-01-01T09:00:00+00:00',
  expires_at: '2027-04-01T09:00:00+00:00',
  next_check_at: '2027-01-10T17:00:00+00:00',
  last_check_at: '2027-01-10T09:00:00+00:00',
  last_outcome: 'nothing',
  last_detail: '',
  failures: 0,
  unread: 0,
  undelivered: false,
  waiting: 0,
  found: [],
  unjudged: [],
  held_until: '',
  ...changes,
});

const found = (n: number, changes = {}) => ({
  title: `Portatile ${n}`, url: `https://shop.example.org/${n}`, site: 'shop.example.org', value: 150, currency: '€', other_currency: false, told_at: '2027-01-09T12:00:00+00:00', at_creation: false, ...changes,
});

function setup(watches: Watch[], { running = true, quiet = '', routes = {} } = {}) {
  const list = { watches };
  const backend = mockBackend({
    [`GET ${BASE}`]: () => jsonResponse({ watches: list.watches, running, quiet_hours: quiet }),
    [`POST ${BASE}/seen`]: () => new Response(null, { status: 204 }),
    [`DELETE ${BASE}/wch_1`]: () => new Response(null, { status: 204 }),
    [`PATCH ${BASE}/wch_1`]: (req) => jsonResponse({ ...list.watches[0], ...req.body }),
    ...routes,
  });
  const notify = vi.fn();
  const confirm = vi.fn(async () => true);
  render(<WatchesTab notify={notify} confirm={confirm} />);
  const sent = (method: string) => backend.requests.filter((r) => r.method === method);
  return { ...backend, list, notify, confirm, sent };
}

const card = async () => within(await screen.findByRole('listitem', { name: 'Portatile sotto 200 euro' }));

beforeEach(() => {
  vi.useFakeTimers({ now: NOW, toFake: ['Date', 'setInterval', 'clearInterval'] });
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('WatchesTab', () => {
  it('dice che cosa si tiene d’occhio, ogni quanto, com’è andato e che cosa si è trovato', async () => {
    setup([watch({ found: [found(2), found(1, { at_creation: true, url: '', site: 'vinted' })], last_detail: 'una fonte non risponde' })]);
    const c = await card();
    expect(c.getByText('price sotto 200')).toBeTruthy();
    expect(c.getByText(/^3 ore fa, niente di nuovo/).textContent).toContain('nota: «una fonte non risponde»');
    expect(c.getByText('tra 5 ore')).toBeTruthy();
    expect(c.getByText('1 aprile 2027')).toBeTruthy();
    const link = c.getByRole('link', { name: 'shop.example.org' });
    expect([link.getAttribute('href'), link.getAttribute('rel')]).toEqual(['https://shop.example.org/2', 'noopener noreferrer']);
    expect(c.getByText(/c'era già/).textContent).toContain('vinted');
    expect(c.queryByText('Nuovo')).toBeNull();
    expect(c.queryByRole('button', { name: 'Rinnova' })).toBeNull();
  });

  it('un testo di una fonte resta testo', async () => {
    setup([watch({ found: [found(1, { title: '<img src=x onerror=alert(1)>' })] })]);
    expect((await card()).getByText('«<img src=x onerror=alert(1)>»')).toBeTruthy();
    expect(document.querySelector('img')).toBeNull();
  });

  it('segna come visto ciò che mostra, e lo lascia in evidenza finché è aperta', async () => {
    const { list, sent } = setup([watch({ unread: 2 })]);
    expect((await card()).getByText('Nuovo')).toBeTruthy();
    await waitFor(() => expect(sent('POST').map((r) => r.path)).toEqual([`${BASE}/seen`]));
    list.watches = [watch()];
    await act(() => vi.advanceTimersByTimeAsync(WATCHES_REFRESH_MS));
    expect((await card()).getByText('Nuovo')).toBeTruthy();
    expect(sent('POST')).toHaveLength(1);
  });

  it('controlla adesso, e dice perché non si può', async () => {
    const { notify } = setup([watch()], {
      routes: { [`POST ${BASE}/wch_1/check`]: () => jsonResponse({ detail: { code: 'too_soon', message: 'Controllato da poco: riprova tra 5 minuti.' } }, 429) },
    });
    fireEvent.click((await card()).getByRole('button', { name: 'Controlla adesso' }));
    await waitFor(() => expect(notify).toHaveBeenCalledWith('error', 'Controllato da poco: riprova tra 5 minuti.'));
  });

  it('un controllo che ferma l’avviso non sembra un successo', async () => {
    const halted = watch({ status: 'halted', last_outcome: 'halted', reason: 'lo strumento è bloccato nelle impostazioni' });
    const { notify } = setup([watch()], { routes: { [`POST ${BASE}/wch_1/check`]: () => jsonResponse(halted) } });
    fireEvent.click((await card()).getByRole('button', { name: 'Controlla adesso' }));
    await waitFor(() => expect(notify).toHaveBeenCalledWith('error', "L'avviso si è fermato: lo strumento è bloccato nelle impostazioni."));
  });

  it('mostra la valuta, i prezzi non confrontabili e ciò che non si è saputo valutare', async () => {
    const other = found(1, { currency: '£', other_currency: true });
    setup([watch({ found: [found(2), other], unjudged: [found(3, { title: 'Annuncio strano', told_at: null })] })]);
    const c = await card();
    expect(c.getByText(/altra valuta/).textContent).toContain('price 150 £ (altra valuta, limite non verificato)');
    expect(c.getByText('Non valutabili: guardale tu')).toBeTruthy();
    expect(c.getByText('«Annuncio strano»')).toBeTruthy();
  });

  it('un controllo non riuscito non sembra un successo', async () => {
    const { notify } = setup([watch()], { routes: { [`POST ${BASE}/wch_1/check`]: () => jsonResponse(watch({ last_outcome: 'failed' })) } });
    fireEvent.click((await card()).getByRole('button', { name: 'Controlla adesso' }));
    await waitFor(() => expect(notify).toHaveBeenCalledWith('error', 'Il controllo non è riuscito: riproverò.'));
  });

  it('mette in pausa, cambia la frequenza ed elimina dopo la conferma', async () => {
    const { sent, confirm } = setup([watch()]);
    const c = await card();
    fireEvent.click(c.getByRole('button', { name: 'Pausa' }));
    await waitFor(() => expect(sent('PATCH').at(-1)?.body).toEqual({ status: 'paused' }));
    const select = c.getByRole('combobox') as HTMLSelectElement;
    await waitFor(() => expect(select.disabled).toBe(false));
    expect([...select.options].map((o) => o.text)).not.toContain('ogni ora');
    fireEvent.change(select, { target: { value: '1440' } });
    await waitFor(() => expect(sent('PATCH').at(-1)?.body).toEqual({ every_minutes: 1440 }));
    await waitFor(() => expect(select.disabled).toBe(false));

    confirm.mockResolvedValueOnce(false);
    fireEvent.click(c.getByRole('button', { name: /^Elimina l'avviso/ }));
    await act(async () => {});
    expect(sent('DELETE')).toEqual([]);
    fireEvent.click(c.getByRole('button', { name: /^Elimina l'avviso/ }));
    expect(await screen.findByText('Nessun avviso')).toBeTruthy();
    expect(sent('DELETE')).toHaveLength(1);
  });

  it('uno fermato dice perché e si riprende; non si controlla a mano', async () => {
    const { sent } = setup([watch({ status: 'halted', reason: 'lo strumento è bloccato nelle impostazioni' })]);
    const c = await card();
    expect(c.getByText('Si è fermato da solo: lo strumento è bloccato nelle impostazioni.')).toBeTruthy();
    expect(c.queryByRole('button', { name: 'Controlla adesso' })).toBeNull();
    fireEvent.click(c.getByRole('button', { name: 'Riprendi' }));
    await waitFor(() => expect(sent('PATCH').at(-1)?.body).toEqual({ status: 'active' }));
  });

  it('vicino alla scadenza si rinnova', async () => {
    const { sent } = setup([watch({ expires_at: '2027-01-15T09:00:00+00:00' })]);
    fireEvent.click((await card()).getByRole('button', { name: 'Rinnova' }));
    await waitFor(() => expect(sent('PATCH').at(-1)?.body).toEqual({ renew: true }));
  });

  it('dice se lo scheduler è spento, se Telegram non risponde, se il server non risponde', async () => {
    setup([watch({ undelivered: true })], { running: false });
    expect((await card()).getByText(/Telegram non ha risposto/)).toBeTruthy();
    expect(screen.getByText(/Lo scheduler delle automazioni è spento/)).toBeTruthy();
    cleanup();
    setup([], { routes: { [`GET ${BASE}`]: () => jsonResponse({}, 500) } });
    expect(await screen.findByText('Non riesco a leggere gli avvisi.')).toBeTruthy();
  });

  it('dice le ore di silenzio e che cosa le aspetta', async () => {
    setup([watch({ held_until: '09:00', last_outcome: 'quiet' })], { quiet: '00:00-09:00' });
    const c = await card();
    expect(screen.getByText(/^Dalle 00:00 alle 09:00 non ti scrivo/).textContent).toContain('allerte della protezione civile');
    expect(c.getByText("C'è qualcosa in attesa: te lo scrivo alle 09:00.")).toBeTruthy();
    expect(c.getByText(/aspettano la fine delle ore di silenzio/)).toBeTruthy();
  });

  it('senza ore di silenzio e senza niente in attesa non ne parla', async () => {
    setup([watch()]);
    await card();
    expect(screen.queryByText(/non ti scrivo/)).toBeNull();
    expect(screen.queryByText(/in attesa/)).toBeNull();
  });

  it('il link di un messaggio apre la scheda nella pagina Automazioni', async () => {
    mockBackend({ [`GET ${BASE}`]: () => jsonResponse({ watches: [watch()], running: true, quiet_hours: '' }) }, [[/automations/, () => jsonResponse([])]]);
    const cleared = vi.fn();
    render(<AutomationsView openWatches unreadWatches={3} onClearInitialRoute={cleared} />);
    await card();
    expect(cleared).toHaveBeenCalled();
    expect(screen.getByRole('button', { name: /^Avvisi/ }).textContent).toContain('3');
  });
});

describe('watchText', () => {
  it.each([[5, 'ogni 5 minuti'], [60, 'ogni ora'], [90, 'ogni 90 minuti'], [480, 'ogni 8 ore'], [1440, 'ogni giorno'], [10080, 'ogni 7 giorni']])('%i minuti: %s', (minutes, text) => {
    expect(everyText(minutes)).toBe(text);
  });

  it('le frequenze partono dal minimo della fonte e tengono quella di adesso', () => {
    expect(everyChoices({ every_minutes: 200, min_minutes: 180 }).slice(0, 3)).toEqual([180, 200, 240]);
  });

  it('il controllo di prima e quello dopo', () => {
    expect(lastCheckText({ last_check_at: null, last_outcome: '' }, NOW)).toBeNull();
    expect(lastCheckText({ last_check_at: '2027-01-10T11:00:00Z', last_outcome: 'nuovo-esito' }, NOW)).toBe('1 ora fa');
    expect(nextCheckText('2027-01-10T11:00:00Z', NOW)).toBe('a momenti');
    expect(nextCheckText('2027-01-10T12:20:00Z', NOW)).toBe('tra 20 minuti');
    expect(nextCheckText('2027-01-13T12:00:00Z', NOW)).toBe('tra 3 giorni');
    expect(expiresSoon('2027-01-20T00:00:00Z', NOW)).toBe(true);
    expect(expiresSoon('2027-03-20T00:00:00Z', NOW)).toBe(false);
  });
});
