// Il collegamento di Telegram sulla pagina di un utente (docs/users/U5_TELEGRAM_CONTRACT.md, 2, 5 e 6).
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { GuestStatus, GuestTelegramStatus, TelegramCode } from '../../api/guest';
import { jsonResponse, mockBackend } from '../../test/backend';
import { ThemeProvider } from '../../theme/ThemeContext';
import { GuestPage } from './GuestPage';

const STATUS: GuestStatus = {
  name: 'bea', assistant_name: 'Marvino', turns_left: 30, turns_per_day: 30, expires_at: null, busy: false,
  role_label: 'Famiglia', max_input_chars: 500, keep_days: 0, tools: [],
};
const CODE = 'codice-inventato-123';
const LINK = `https://t.me/bot_di_prova?start=${CODE}`;
const EXPIRES = new Date(2030, 0, 1, 14, 35).toISOString();
const code = (over: Partial<TelegramCode> = {}): TelegramCode => ({ code: CODE, link: LINK, expires_at: EXPIRES, ...over });
const OFF: GuestTelegramStatus = { allowed: true, linked: false, available: true };

beforeEach(() => {
  Element.prototype.scrollIntoView = vi.fn();
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

type Routes = Parameters<typeof mockBackend>[0];

/** `null`: un server precedente, che non manda il campo. */
async function setup(telegram: GuestTelegramStatus | null = OFF, routes: Routes = {}) {
  const data: { telegram: GuestTelegramStatus | null } = { telegram };
  const backend = mockBackend({
    'GET /v1/guest': () => jsonResponse({ ...STATUS, ...(data.telegram && { telegram: data.telegram }) }),
    'GET /v1/guest/requests': () => jsonResponse({ requests: [] }),
    'POST /v1/guest/telegram': () => jsonResponse(code(), 201),
    'DELETE /v1/guest/telegram': () => {
      data.telegram = OFF;
      return new Response(null, { status: 204 });
    },
    ...routes,
  });
  render(
    <ThemeProvider>
      <GuestPage />
    </ThemeProvider>,
  );
  await screen.findByRole('heading', { name: 'Marvino' });
  await screen.findByText(/Messaggi rimasti oggi/);
  const sent = (method: string, path = '/v1/guest/telegram') => backend.requests.filter((r) => r.method === method && r.path === path);
  return { data, sent };
}

const connect = () => screen.queryByRole('button', { name: 'Collega Telegram' });
const panel = () => screen.queryByRole('region', { name: 'Collega Telegram' });
const open = async () => {
  fireEvent.click(connect()!);
  return within(await screen.findByRole('region', { name: 'Collega Telegram' }));
};
const back = () => act(async () => void window.dispatchEvent(new Event('focus')));
const unlinkButton = () => screen.queryByRole('button', { name: 'Scollega' });
const failure = (status: number, errorCode: string) => () => jsonResponse({ detail: { code: errorCode } }, status);

describe('chi vede il pulsante', () => {
  it.each([
    ['un server che non ne parla', null],
    ['un ruolo che non lo permette', { allowed: false, linked: false, available: true }],
  ])('%s: niente di Telegram', async (_, telegram) => {
    await setup(telegram);
    expect(screen.queryByText(/Telegram/)).toBeNull();
    expect(connect()).toBeNull();
    expect(unlinkButton()).toBeNull();
  });

  it('bot spento: nessun pulsante, lo dice una frase', async () => {
    await setup({ allowed: true, linked: false, available: false });
    expect(screen.getByText('Telegram ora non è disponibile.')).toBeTruthy();
    expect(connect()).toBeNull();
  });
});

describe('il riquadro', () => {
  it('ha il link in un\'altra scheda, il messaggio da mandare e la scadenza', async () => {
    const { sent } = await setup();
    expect(sent('POST')).toEqual([]);
    const region = await open();
    const link = region.getByRole('link', { name: 'Apri Telegram' });
    expect(link.getAttribute('href')).toBe(LINK);
    expect(link.getAttribute('target')).toBe('_blank');
    expect(link.getAttribute('rel')).toBe('noopener noreferrer');
    expect(region.getByText(`/start ${CODE}`)).toBeTruthy();
    expect(region.getByText('Vale una volta sola, fino alle 14:35.')).toBeTruthy();
    expect(sent('POST')).toHaveLength(1);
    expect(document.activeElement).toBe(panel());
  });

  it('senza link solo il testo', async () => {
    await setup(OFF, { 'POST /v1/guest/telegram': () => jsonResponse(code({ link: null }), 201) });
    const region = await open();
    expect(region.queryByRole('link')).toBeNull();
    expect(region.getByText('Manda questo messaggio al bot su Telegram:')).toBeTruthy();
    expect(region.getByText(`/start ${CODE}`)).toBeTruthy();
  });

  it('«Copia» copia il messaggio intero', async () => {
    const writeText = vi.fn(async () => {});
    vi.stubGlobal('navigator', { clipboard: { writeText }, userAgent: 'prova' });
    await setup();
    const region = await open();
    await act(async () => void fireEvent.click(region.getByRole('button', { name: 'Copia' })));
    expect(writeText).toHaveBeenCalledWith(`/start ${CODE}`);
    expect(region.getByRole('button', { name: 'Copiato' })).toBeTruthy();
  });

  it.each([
    ['«Chiudi»', () => fireEvent.click(screen.getByRole('button', { name: 'Chiudi' }))],
    ['Esc', () => fireEvent.keyDown(document.activeElement!, { key: 'Escape' })],
    ['il suo pulsante', () => fireEvent.click(connect()!)],
  ])('si chiude con %s: il codice se ne va, e riaprendo se ne chiede un altro', async (_, shut) => {
    let calls = 0;
    const { sent } = await setup(OFF, {
      'POST /v1/guest/telegram': () => jsonResponse(code(calls++ ? { code: 'secondo', link: null } : {}), 201),
    });
    await open();
    shut();
    expect(panel()).toBeNull();
    expect(document.body.innerHTML).not.toContain(CODE);
    expect(document.activeElement).toBe(connect());
    const again = await open();
    expect(again.getByText('/start secondo')).toBeTruthy();
    expect(sent('POST')).toHaveLength(2);
  });

  it('il codice non finisce nella memoria del browser, nell\'indirizzo o nella console', async () => {
    const stored = vi.spyOn(Storage.prototype, 'setItem');
    const logged = (['log', 'info', 'warn', 'error', 'debug'] as const).map((level) => vi.spyOn(console, level));
    await setup();
    const region = await open();
    region.getByText(`/start ${CODE}`);
    const written = [...stored.mock.calls, ...logged.flatMap((spy) => spy.mock.calls)];
    expect(JSON.stringify(written)).not.toContain(CODE);
    expect(JSON.stringify([{ ...localStorage }, { ...sessionStorage }, window.location.href])).not.toContain(CODE);
  });
});

describe('dopo il collegamento', () => {
  it.each([
    ['il focus', () => window.dispatchEvent(new Event('focus'))],
    ['il ritorno in vista', () => document.dispatchEvent(new Event('visibilitychange'))],
  ])('con %s si rilegge: il riquadro si chiude e dice che è collegato', async (_, event) => {
    const { data } = await setup();
    await open();
    data.telegram = { allowed: true, linked: true, available: true };
    await act(async () => void event());
    await screen.findByText('Telegram collegato');
    expect(panel()).toBeNull();
    expect(connect()).toBeNull();
    expect(document.body.innerHTML).not.toContain(CODE);
    // Scollegato altrove: non riappare il riquadro di prima
    data.telegram = OFF;
    await back();
    await waitFor(() => expect(connect()).toBeTruthy());
    expect(panel()).toBeNull();
  });

  it('una pagina nascosta non rilegge', async () => {
    const { sent } = await setup();
    vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden');
    await act(async () => void document.dispatchEvent(new Event('visibilitychange')));
    expect(sent('GET', '/v1/guest')).toHaveLength(1);
  });

  it('un codice arrivato quando è già collegato si butta', async () => {
    let release!: (res: Response) => void;
    const { data } = await setup(OFF, { 'POST /v1/guest/telegram': () => new Promise<Response>((resolve) => (release = resolve)) });
    fireEvent.click(connect()!);
    data.telegram = { allowed: true, linked: true, available: true };
    await back();
    await screen.findByText('Telegram collegato');
    await act(async () => release(jsonResponse(code(), 201)));
    data.telegram = OFF;
    await back();
    await waitFor(() => expect(connect()).toBeTruthy());
    expect(panel()).toBeNull();
  });

  it('una rilettura che non riesce lascia tutto com\'è, senza avvisi', async () => {
    let calls = 0;
    await setup(OFF, {
      'GET /v1/guest': () => (calls++ ? jsonResponse({ detail: 'guasto' }, 500) : jsonResponse({ ...STATUS, telegram: OFF })),
    });
    await back();
    expect(calls).toBe(2);
    expect(connect()).toBeTruthy();
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('«Scollega» chiede conferma, poi scollega', async () => {
    const { sent } = await setup({ allowed: true, linked: true, available: false });
    fireEvent.click(unlinkButton()!);
    fireEvent.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Annulla' }));
    expect(sent('DELETE')).toEqual([]);
    fireEvent.click(unlinkButton()!);
    fireEvent.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Scollega' }));
    await waitFor(() => expect(connect()).toBeTruthy());
    expect(sent('DELETE')).toHaveLength(1);
    expect(screen.queryByText('Telegram collegato')).toBeNull();
  });
});

describe('i rifiuti', () => {
  it('403: lo dice in una frase, che resta anche quando il pulsante sparisce', async () => {
    const holder: { data?: { telegram: GuestTelegramStatus | null } } = {};
    const { data } = await setup(OFF, {
      'POST /v1/guest/telegram': () => {
        holder.data!.telegram = { allowed: false, linked: false, available: true };
        return failure(403, 'not_allowed')();
      },
    });
    holder.data = data;
    fireEvent.click(connect()!);
    await waitFor(() => expect(connect()).toBeNull());
    expect(screen.getByRole('alert').textContent).toBe('Il tuo ruolo non permette di usare Telegram.');
  });

  it('409: lo dice in una frase', async () => {
    await setup(OFF, { 'POST /v1/guest/telegram': failure(409, 'no_telegram') });
    fireEvent.click(connect()!);
    expect((await screen.findByRole('alert')).textContent).toBe('Telegram ora non è disponibile.');
    expect(panel()).toBeNull();
  });

  it('409 con il bot risultato spento: la frase una volta sola', async () => {
    const holder: { data?: { telegram: GuestTelegramStatus | null } } = {};
    const { data } = await setup(OFF, {
      'POST /v1/guest/telegram': () => {
        holder.data!.telegram = { ...OFF, available: false };
        return failure(409, 'no_telegram')();
      },
    });
    holder.data = data;
    fireEvent.click(connect()!);
    await waitFor(() => expect(connect()).toBeNull());
    expect(screen.getAllByText('Telegram ora non è disponibile.')).toHaveLength(1);
  });
});
