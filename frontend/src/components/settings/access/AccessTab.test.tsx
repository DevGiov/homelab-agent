// «Accesso»: il primo utente, la password, le sessioni e le chiavi con nome.
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { getAccess, markUsed } from '../../../api/access';
import type { AccessKey, Session } from '../../../api/auth';
import { http, initApiConfig } from '../../../api/http';
import { jsonResponse, type RecordedRequest } from '../../../test/backend';
import { fakeInstallation, INSTALLATION_KEY } from '../../../test/installation';
import { AccessTab } from './AccessTab';

const page = vi.hoisted(() => ({ plain: true }));
vi.mock('../../../utils/plainHttp', () => ({ isPlainHttp: () => page.plain }));

const PASSWORD = 'password-inventata';
const NEW_PASSWORD = 'un-altra-inventata';
const VALUE = 'valore-finto-di-una-chiave';
const IPHONE = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1';
const ago = new Date(Date.now() - 3 * 60_000).toISOString();

const session = (id: string, client: string, current = false): Session => ({ id, client, created_at: ago, last_used_at: ago, current });
const key: AccessKey = { id: 'k1', name: 'Script di prova', created_at: ago, last_used_at: null };

const writeText = vi.fn();

beforeEach(() => {
  localStorage.clear();
  page.plain = true;
  writeText.mockReset().mockResolvedValue(undefined);
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } });
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

interface Options {
  user?: boolean;
  keys?: AccessKey[];
  password?: (req: RecordedRequest) => Response;
}

async function setup({ user = true, keys = [], password }: Options = {}) {
  const data = { keys: [...keys], sessions: [session('s1', 'Mozilla/5.0 (X11; Linux x86_64) Gecko/20100101 Firefox/140.0', true), session('s2', IPHONE)] };
  const backend = fakeInstallation(
    {
      'GET /v1/auth/me': () =>
        jsonResponse(
          backend.state.user
            ? { login: true, session_id: 's1', user: { id: 'u1', name: 'anna' } }
            : { login: false, session_id: null, user: null },
        ),
      'POST /v1/auth/setup': () => {
        backend.state.user = true;
        backend.state.signedIn = true;
        return jsonResponse({ user: { id: 'u1', name: 'anna' } }, 201);
      },
      'GET /v1/auth/sessions': () => jsonResponse({ sessions: data.sessions }),
      'DELETE /v1/auth/sessions': () => {
        data.sessions = data.sessions.filter((s) => s.current);
        return new Response(null, { status: 204 });
      },
      'DELETE /v1/auth/sessions/s2': () => {
        data.sessions = data.sessions.filter((s) => s.id !== 's2');
        return new Response(null, { status: 204 });
      },
      'GET /v1/auth/users': () => jsonResponse({ users: [] }),
      'GET /v1/roles': () => jsonResponse({ roles: [], tools: [] }),
      'GET /v1/auth/keys': () => jsonResponse({ keys: data.keys }),
      'POST /v1/auth/keys': (req) => {
        const made = { ...key, id: 'k2', name: req.body.name };
        data.keys = [...data.keys, made];
        return jsonResponse({ key: made, value: VALUE }, 201);
      },
      'DELETE /v1/auth/keys/k1': () => {
        data.keys = [];
        return new Response(null, { status: 204 });
      },
      'POST /v1/auth/password': (req) => {
        if (password) return password(req);
        if (req.body.revoke_keys) data.keys = [];
        return new Response(null, { status: 204 });
      },
    },
    { user, signedIn: user },
  );
  await initApiConfig();
  render(<AccessTab />);
  return backend;
}

const field = (label: string | RegExp) => screen.getByLabelText(label) as HTMLInputElement;
const type = (label: string | RegExp, value: string) => fireEvent.change(field(label), { target: { value } });
const button = (name: string | RegExp) => screen.getByRole('button', { name }) as HTMLButtonElement;
const spyLogs = () => (['log', 'info', 'warn', 'error', 'debug'] as const).map((m) => vi.spyOn(console, m));
const stored = () => JSON.stringify({ ...localStorage }) + JSON.stringify({ ...sessionStorage });

const fillSetup = (password: string, repeat = password) => {
  type('Nome', 'anna');
  type(/^Password/, password);
  type('Ripeti la password', repeat);
  fireEvent.submit(button("Crea l'accesso").closest('form')!);
};

describe('senza un utente', () => {
  it('spiega cosa cambia, con i campi per il gestore delle password', async () => {
    await setup({ user: false });
    const form = (await screen.findByText('Crea il tuo accesso')).closest('form')!;
    expect(form.textContent).toContain('ogni dispositivo della rete deve entrare');
    expect(form.textContent).toContain('smettono di funzionare');
    expect(form.textContent).toContain('python -m app.users reset <nome>');
    expect(field('Nome').autocomplete).toBe('username');
    expect(field(/^Password/).autocomplete).toBe('new-password');
    expect(field('Ripeti la password').autocomplete).toBe('new-password');
    expect(screen.queryByRole('button', { name: 'Esci' })).toBeNull();
  });

  it('in http avvisa che la password viaggia in chiaro; in https no', async () => {
    await setup({ user: false });
    expect((await screen.findByText(/viaggia non cifrata/)).textContent).toContain('https');
    cleanup();
    page.plain = false;
    await setup({ user: false });
    await screen.findByText('Crea il tuo accesso');
    expect(screen.queryByText(/viaggia non cifrata/)).toBeNull();
  });

  it('password corta o ripetuta male non partono', async () => {
    const { sent } = await setup({ user: false });
    await screen.findByText('Crea il tuo accesso');
    fillSetup('corta');
    expect(screen.getByRole('alert').textContent).toBe('La password deve avere almeno 10 caratteri.');
    fillSetup(PASSWORD, NEW_PASSWORD);
    expect(screen.getByRole('alert').textContent).toBe('Le due password non sono uguali.');
    expect(sent('POST', '/v1/auth/setup')).toHaveLength(0);
  });

  it('crea il primo utente con la chiave di ancora, poi non la manda più', async () => {
    const logs = spyLogs();
    const { sent, requests } = await setup({ user: false });
    await screen.findByText('Crea il tuo accesso');
    fillSetup(PASSWORD);
    await screen.findByRole('button', { name: 'Esci' });
    const [made] = sent('POST', '/v1/auth/setup');
    expect(made.body).toEqual({ name: 'anna', password: PASSWORD });
    expect(made.headers.get('X-API-Key')).toBe(INSTALLATION_KEY);
    expect(getAccess()).toMatchObject({ login: true, locked: false });
    await waitFor(() => expect(sent('GET', '/v1/auth/keys')).toHaveLength(1));
    expect(requests.slice(requests.indexOf(made) + 1).filter((r) => r.headers.has('X-API-Key'))).toEqual([]);
    expect(stored()).not.toContain(PASSWORD);
    expect(JSON.stringify(logs.flatMap((l) => l.mock.calls))).not.toContain(PASSWORD);
  });
});

describe('sessioni', () => {
  it('nome leggibile, ultimo uso, «questa» senza «Chiudi»', async () => {
    await setup();
    const mine = await screen.findByTestId('session-s1');
    expect(mine.textContent).toContain('Firefox su Linux');
    expect(mine.textContent).toContain('questa');
    expect(within(mine).queryByRole('button')).toBeNull();
    const phone = screen.getByTestId('session-s2');
    expect(phone.textContent).toContain('Safari su iPhone');
    expect(phone.textContent).toContain('Usata 3 minuti fa');
    expect(screen.getByText('anna')).toBeTruthy();
  });

  it('«Chiudi» ne chiude una e rilegge l\'elenco', async () => {
    const { sent } = await setup();
    fireEvent.click(await screen.findByRole('button', { name: 'Chiudi Safari su iPhone' }));
    await waitFor(() => expect(screen.queryByTestId('session-s2')).toBeNull());
    expect(sent('DELETE', '/v1/auth/sessions/s2')).toHaveLength(1);
  });

  it('«Chiudi tutte le altre»', async () => {
    const { sent } = await setup();
    fireEvent.click(await screen.findByRole('button', { name: 'Chiudi tutte le altre' }));
    await waitFor(() => expect(screen.queryByTestId('session-s2')).toBeNull());
    expect(sent('DELETE', '/v1/auth/sessions')).toHaveLength(1);
    expect(screen.queryByRole('button', { name: 'Chiudi tutte le altre' })).toBeNull();
  });

  it('«Esci» chiude e non lascia l\'app sotto il login', async () => {
    const { sent, state } = await setup();
    await screen.findByTestId('session-s1');
    markUsed();
    state.signedIn = false;
    fireEvent.click(button('Esci'));
    // La sessione era già finita: si esce comunque
    await waitFor(() => expect(getAccess()).toMatchObject({ locked: true, covering: false }));
    expect(sent('POST', '/v1/auth/logout')).toHaveLength(1);
  });
});

describe('cambio della password', () => {
  const change = (current = PASSWORD, next = NEW_PASSWORD) => {
    type('Password di adesso', current);
    type(/^Password nuova \(/, next);
    type('Ripeti la password nuova', next);
    fireEvent.submit(button('Cambia la password').closest('form')!);
  };

  it('senza chiavi non c\'è la casella, e il corpo non la nomina', async () => {
    const { sent } = await setup();
    await screen.findByText("Non c'è ancora nessuna chiave.");
    expect(screen.queryByRole('checkbox')).toBeNull();
    expect(field('Password di adesso').autocomplete).toBe('current-password');
    expect(field(/^Password nuova \(/).autocomplete).toBe('new-password');
    const sessionsBefore = sent('GET', '/v1/auth/sessions').length;
    change();
    expect((await screen.findByRole('status')).textContent).toBe('Password cambiata: le altre sessioni sono chiuse.');
    expect(sent('POST', '/v1/auth/password')[0].body).toEqual({ current: PASSWORD, new: NEW_PASSWORD });
    await waitFor(() => expect(sent('GET', '/v1/auth/sessions').length).toBe(sessionsBefore + 1));
    expect(field('Password di adesso').value).toBe('');
    expect(stored()).not.toContain(NEW_PASSWORD);
  });

  it('con le chiavi la casella è spenta; accesa, le revoca e l\'elenco si rilegge', async () => {
    const { sent } = await setup({ keys: [key] });
    const box = (await screen.findByRole('checkbox', { name: 'Revoca anche le chiavi degli script' })) as HTMLInputElement;
    expect(box.checked).toBe(false);
    change();
    await screen.findByRole('status');
    expect(sent('POST', '/v1/auth/password')[0].body).not.toHaveProperty('revoke_keys');

    fireEvent.click(box);
    change();
    await waitFor(() => expect(screen.queryByTestId('key-k1')).toBeNull());
    expect(sent('POST', '/v1/auth/password')[1].body).toEqual({ current: PASSWORD, new: NEW_PASSWORD, revoke_keys: true });
    expect(screen.getByRole('status').textContent).toContain('chiavi degli script revocate');
    expect(screen.queryByRole('checkbox')).toBeNull();
  });

  it('il cambio dà un cookie nuovo: un rifiuto in ritardo non riporta al login', async () => {
    const { state } = await setup();
    await screen.findByTestId('session-s1');
    state.signedIn = false;
    let answer!: (res: Response) => void;
    let first = true;
    const inner = globalThis.fetch;
    vi.stubGlobal('fetch', (url: string, init?: RequestInit) => {
      if (url !== '/v1/slow') return inner(url, init);
      if (!first) return Promise.resolve(jsonResponse('ok'));
      first = false;
      return new Promise<Response>((resolve) => (answer = resolve));
    });
    const slow = http.get('/slow');
    await act(() => new Promise((resolve) => setTimeout(resolve)));
    state.signedIn = true;
    change();
    await screen.findByRole('status');
    answer(jsonResponse({ detail: { code: 'login_required', message: 'no' } }, 401));
    await expect(slow).resolves.toBe('ok');
    expect(getAccess().locked).toBe(false);
  });

  it('password di adesso sbagliata: lo dice, senza mandare al login', async () => {
    const { sent } = await setup({
      password: () => jsonResponse({ detail: { code: 'wrong_credentials', message: 'Nome o password sbagliati.' } }, 401),
    });
    await screen.findByTestId('session-s1');
    change('sbagliata-di-sicuro');
    expect((await screen.findByRole('alert')).textContent).toBe('La password di adesso è sbagliata.');
    expect(sent('POST', '/v1/auth/password')).toHaveLength(1);
    expect(getAccess().locked).toBe(false);
  });

  it('429: conto alla rovescia e pulsante spento', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    await setup({
      password: () =>
        new Response(JSON.stringify({ detail: { code: 'wait', message: 'Troppi tentativi: riprova tra 30 secondi.' } }), {
          status: 429,
          headers: { 'Retry-After': '30' },
        }),
    });
    await screen.findByTestId('session-s1');
    change();
    await waitFor(() => expect(button('Cambia la password').disabled).toBe(true));
    await act(() => vi.advanceTimersByTimeAsync(15_000));
    expect(screen.getByTestId('password-error').textContent).toMatch(/riprova tra 1[45] secondi/);
    await act(() => vi.advanceTimersByTimeAsync(16_000));
    expect(button('Cambia la password').disabled).toBe(false);
    expect(screen.queryByTestId('password-error')).toBeNull();
  });
});

describe('chiavi con nome', () => {
  it('il valore si vede una volta, si copia, e chiusa la finestra non resta da nessuna parte', async () => {
    const logs = spyLogs();
    const { sent } = await setup();
    await screen.findByText("Non c'è ancora nessuna chiave.");
    type('Nome della chiave', 'Backup');
    fireEvent.click(button('Crea chiave'));

    const dialog = await screen.findByRole('dialog', { name: 'Chiave «Backup»' });
    expect(within(dialog).getByTestId('access-key').textContent).toBe(VALUE);
    expect(dialog.textContent).toContain('non si potrà più leggere');
    expect(sent('POST', '/v1/auth/keys')[0].body).toEqual({ name: 'Backup' });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Copia' }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(VALUE));
    // Esc e un tocco fuori non la chiudono
    fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
    expect(screen.getByRole('dialog')).toBeTruthy();

    fireEvent.click(within(dialog).getByRole('button', { name: 'Ho salvato la chiave' }));

    expect(screen.queryByRole('dialog')).toBeNull();
    expect(document.body.innerHTML).not.toContain(VALUE);
    expect([...document.querySelectorAll('input, textarea')].map((e) => (e as HTMLInputElement).value).join()).not.toContain(VALUE);
    expect(stored()).not.toContain(VALUE);
    expect(window.location.href).not.toContain(VALUE);
    expect(JSON.stringify(logs.flatMap((l) => l.mock.calls))).not.toContain(VALUE);
    expect((await screen.findByTestId('key-k2')).textContent).toContain('Mai usata');
  });

  it('la revoca chiede conferma', async () => {
    const { sent } = await setup({ keys: [{ ...key, last_used_at: ago }] });
    expect((await screen.findByTestId('key-k1')).textContent).toContain('Usata 3 minuti fa');
    fireEvent.click(button('Revoca Script di prova'));
    fireEvent.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Annulla' }));
    expect(sent('DELETE', '/v1/auth/keys/k1')).toHaveLength(0);

    fireEvent.click(button('Revoca Script di prova'));
    fireEvent.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Revoca' }));
    await waitFor(() => expect(screen.queryByTestId('key-k1')).toBeNull());
    expect(sent('DELETE', '/v1/auth/keys/k1')).toHaveLength(1);
  });
});
