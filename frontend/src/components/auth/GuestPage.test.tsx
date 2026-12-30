// La pagina di un ospite (docs/users/U3_GUEST_CONTRACT.md, 6), dentro l'app intera: cosa mostra e cosa non chiama mai.
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { getAccess } from '../../api/access';
import { http, initApiConfig } from '../../api/http';
import { App } from '../../App';
import { jsonResponse, openSseResponse, sseResponse, type RecordedRequest } from '../../test/backend';
import { fakeInstallation, PASSWORD } from '../../test/installation';

// Si importa qui: la prima trasformazione, lenta sotto carico, non conta nelle attese
import './GuestPage';

const status = {
  name: 'Ospite', assistant_name: 'Marvino', turns_left: 30, turns_per_day: 30, expires_at: null, busy: false,
  role_label: 'Ospite', max_input_chars: 2000, keep_days: 0, tools: [{ title: 'Ricerca web', access: 'free' }],
};
const me = (role: string) => jsonResponse({ login: true, session_id: 's1', user: { id: 'u1', name: 'ospite' }, role });
const NOTICE = 'Accesso «Ospite». Può usare: Ricerca web. La conversazione non si salva e si cancella quando esci.';

beforeEach(() => {
  Element.prototype.scrollIntoView = vi.fn();
  localStorage.clear();
  window.history.replaceState(null, '', '/');
});
afterEach(cleanup);

type Routes = Parameters<typeof fakeInstallation>[0];

async function asGuest(routes: Routes = {}) {
  let left = 30;
  const backend = fakeInstallation(
    {
      'GET /v1/auth/me': () => me('guest'),
      'GET /v1/guest': () => jsonResponse({ ...status, turns_left: left-- }),
      'POST /v1/guest/stop': () => new Response(null, { status: 204 }),
      'DELETE /v1/guest/chat': () => new Response(null, { status: 204 }),
      'GET /v1/guest/requests': () => jsonResponse({ requests: [] }),
      'POST /v1/auth/logout': () => new Response(null, { status: 204 }),
      ...routes,
    },
    { signedIn: true },
  );
  void initApiConfig();
  render(<App />);
  // Il primo disegno dell'app intera, sotto carico, può superare il secondo di attesa di base
  await screen.findByRole('heading', { name: 'Marvino' }, { timeout: 5000 });
  return backend;
}

const field = () => screen.getByLabelText('Messaggio') as HTMLTextAreaElement;
const write = (text: string) => fireEvent.change(field(), { target: { value: text } });
const press = () => fireEvent.keyDown(field(), { key: 'Enter' });
const answer = (text: string) => () => sseResponse([{ type: 'content', delta: text }, { type: 'final', response: { response: text } }, '[DONE]']);

/** Le sole richieste che la pagina di un ospite può fare. */
const ALLOWED = /^\/(config\.json|v1\/auth\/(me|login|logout)|v1\/guest(\/(message|stop|chat|requests))?)$/;
const paths = (requests: RecordedRequest[]) => [...new Set(requests.map((r) => r.path))];

describe('la pagina di un ospite', () => {
  it('al posto dell\'app, che non si carica nemmeno: nessuna chiamata alle route chiuse', async () => {
    const { requests } = await asGuest({ 'POST /v1/guest/message': answer('Ciao.') });
    expect(screen.queryByRole('navigation', { name: 'Viste' })).toBeNull();
    expect(screen.getByText(NOTICE)).toBeTruthy();
    expect(await screen.findByText('Messaggi rimasti oggi: 30 di 30')).toBeTruthy();
    expect(document.activeElement).toBe(field());
    write('Ciao');
    press();
    await screen.findByText('Ciao.');
    await screen.findByText('Messaggi rimasti oggi: 29 di 30');
    expect(paths(requests).filter((p) => !ALLOWED.test(p))).toEqual([]);
  });

  it('manda solo il testo, con Invio; Maiusc+Invio va a capo', async () => {
    const { sent } = await asGuest({ 'POST /v1/guest/message': answer('Sereno.') });
    write('Che tempo farà?');
    fireEvent.keyDown(field(), { key: 'Enter', shiftKey: true });
    expect(sent('POST', '/v1/guest/message')).toEqual([]);
    press();
    await screen.findByText('Sereno.');
    expect(sent('POST', '/v1/guest/message')[0].body).toEqual({ text: 'Che tempo farà?', keep: 0 });
    expect(within(screen.getByRole('log')).getByText('Che tempo farà?')).toBeTruthy();
    expect(field().value).toBe('');
  });

  it('dice che sta cercando, si ferma, e mostra l\'errore del server', async () => {
    let stream!: ReturnType<typeof openSseResponse>;
    const { sent } = await asGuest({ 'POST /v1/guest/message': () => (stream = openSseResponse([{ type: 'step', tool: 'web_search', title: 'Ricerca web' }])) });
    write('Ciao');
    press();
    await screen.findByText('Cerco sul web...');
    fireEvent.click(screen.getByRole('button', { name: 'Ferma' }));
    await waitFor(() => expect(sent('POST', '/v1/guest/stop')).toHaveLength(1));
    await act(async () => {
      stream.push([{ type: 'content', delta: 'a metà' }, { type: 'error', error: 'L\'assistente è occupato: riprova tra poco.' }, '[DONE]']);
    });
    await screen.findByText('L\'assistente è occupato: riprova tra poco.');
    expect(screen.queryByText('Cerco sul web...')).toBeNull();
    expect(screen.getByRole('button', { name: 'Invia' })).toBeTruthy();
  });

  it('un turno che non parte lascia il testo nel campo', async () => {
    await asGuest({
      'POST /v1/guest/message': () => jsonResponse({ detail: { code: 'quota', message: 'Per oggi i messaggi sono finiti: torna domani.' } }, 429),
    });
    write('ancora una');
    press();
    await screen.findByText('Per oggi i messaggi sono finiti: torna domani.');
    expect(field().value).toBe('ancora una');
    expect(within(screen.getByRole('log')).queryByText('ancora una')).toBeNull();
  });

  it('«Nuova conversazione» la dimentica anche sul server', async () => {
    const { sent } = await asGuest({ 'POST /v1/guest/message': answer('Prima risposta.') });
    write('primo');
    press();
    await screen.findByText('Prima risposta.');
    fireEvent.click(screen.getByRole('button', { name: 'Nuova conversazione' }));
    await waitFor(() => expect(screen.queryByText('Prima risposta.')).toBeNull());
    expect(sent('DELETE', '/v1/guest/chat')).toHaveLength(1);
  });

  it('«Esci» porta al login e non lascia niente sotto', async () => {
    const { sent } = await asGuest({ 'POST /v1/guest/message': answer('Cose dette.') });
    write('x');
    press();
    await screen.findByText('Cose dette.');
    fireEvent.click(screen.getByRole('button', { name: 'Esci' }));
    await screen.findByRole('dialog', { name: 'Accedi' });
    expect(sent('POST', '/v1/auth/logout')).toHaveLength(1);
    expect(screen.queryByText('Cose dette.')).toBeNull();
  });

  it('non carica niente da fuori: immagini, proposte di automazione e diagrammi restano testo', async () => {
    const text = [
      '![gatto](https://esempio.org/gatto.png)',
      '![locale](/v1/uploads/x.png)',
      '[evento](#event-abc)',
      '```automation_proposal\n{"id":"a","name":"A"}\n```',
      '```mermaid\ngraph TD; A-->B\n```',
    ].join('\n\n');
    const { requests } = await asGuest({ 'POST /v1/guest/message': answer(text) });
    write('x');
    press();
    await screen.findByText('Immagine non caricata: gatto');
    await act(() => new Promise((resolve) => setTimeout(resolve, 50)));
    const log = screen.getByRole('log');
    expect(log.querySelector('img')).toBeNull();
    expect(within(log).queryByRole('link')).toBeNull();
    expect(within(log).getAllByRole('group', { name: /^Codice/ }).map((block) => block.getAttribute('aria-label'))).toEqual([
      'Codice automation_proposal',
      'Codice mermaid',
    ]);
    expect(paths(requests).filter((p) => !ALLOWED.test(p))).toEqual([]);
  });
});

describe('chi è entrato', () => {
  it('con un ruolo creato dall\'amministratore: la pagina dell\'utente, e l\'app non si carica nemmeno', async () => {
    const { requests } = fakeInstallation(
      {
        'GET /v1/auth/me': () => me('r_ab12cd34'),
        'GET /v1/guest': () => jsonResponse({ ...status, role_label: 'Famiglia' }),
        'GET /v1/guest/requests': () => jsonResponse({ requests: [] }),
      },
      { signedIn: true },
    );
    void initApiConfig();
    render(<App />);
    await screen.findByRole('heading', { name: 'Marvino' }, { timeout: 5000 });
    expect(screen.queryByRole('navigation', { name: 'Viste', hidden: true })).toBeNull();
    expect(paths(requests).filter((p) => !ALLOWED.test(p))).toEqual([]);
  });

  it('con un ruolo creato dall\'amministratore che entra dal login: stessa cosa', async () => {
    const { requests } = fakeInstallation({
      'GET /v1/auth/me': () => me('r_ab12cd34'),
      'GET /v1/guest': () => jsonResponse(status),
      'GET /v1/guest/requests': () => jsonResponse({ requests: [] }),
    });
    void initApiConfig();
    render(<App />);
    await screen.findByRole('dialog', { name: 'Accedi' }, { timeout: 5000 });
    fireEvent.change(screen.getByLabelText('Nome'), { target: { value: 'bea' } });
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: PASSWORD } });
    fireEvent.submit(screen.getByRole('button', { name: 'Entra' }).closest('form')!);
    await screen.findByRole('heading', { name: 'Marvino' });
    expect(paths(requests).filter((p) => !ALLOWED.test(p))).toEqual([]);
  });

  it('non si rilegge niente col passare del tempo: la pagina non ha attese periodiche', async () => {
    const { requests } = await asGuest();
    await screen.findByText('Messaggi rimasti oggi: 30 di 30');
    vi.useFakeTimers();
    try {
      const before = requests.length;
      await act(() => vi.advanceTimersByTimeAsync(10 * 60_000));
      expect(requests.length).toBe(before);
    } finally {
      vi.useRealTimers();
    }
  });

  it('un ospite che entra sopra l\'app dell\'amministratore non la vede', async () => {
    let role: 'admin' | 'guest' = 'admin';
    const { state } = fakeInstallation(
      {
        'GET /v1/auth/me': () => me(role),
        'GET /v1/guest': () => jsonResponse(status),
        'GET /v1/threads': () => jsonResponse([]),
        'GET /v1/proposals': () => jsonResponse({ items: [], total: 0 }),
      },
      { signedIn: true },
    );
    void initApiConfig();
    render(<App />);
    await screen.findByRole('navigation', { name: 'Viste' });
    await waitFor(() => expect(getAccess().role).toBe('admin'));

    // La sessione dell'amministratore finisce con l'app aperta, ed entra un ospite
    state.signedIn = false;
    await act(async () => void (await http.get('/threads').catch(() => {})));
    await screen.findByRole('dialog', { name: 'Accedi' });
    role = 'guest';
    fireEvent.change(screen.getByLabelText('Nome'), { target: { value: 'ospite' } });
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: PASSWORD } });
    fireEvent.submit(screen.getByRole('button', { name: 'Entra' }).closest('form')!);

    await screen.findByRole('heading', { name: 'Marvino' });
    expect(screen.queryByRole('navigation', { name: 'Viste', hidden: true })).toBeNull();
  });

  it('il cookie diventato di un ospite in un\'altra scheda: al primo rifiuto l\'app se ne va', async () => {
    let role: 'admin' | 'guest' = 'admin';
    fakeInstallation(
      {
        'GET /v1/auth/me': () => me(role),
        'GET /v1/guest': () => jsonResponse(status),
        'GET /v1/threads': () => (role === 'admin' ? jsonResponse([]) : jsonResponse({ detail: { code: 'not_allowed', message: 'no' } }, 403)),
        'GET /v1/proposals': () => jsonResponse({ items: [], total: 0 }),
      },
      { signedIn: true },
    );
    void initApiConfig();
    render(<App />);
    await screen.findByRole('navigation', { name: 'Viste' });
    role = 'guest';
    await act(async () => void (await http.get('/threads').catch(() => {})));
    await screen.findByRole('heading', { name: 'Marvino' });
    expect(screen.queryByRole('navigation', { name: 'Viste', hidden: true })).toBeNull();
  });

  it('finché non si sa, l\'app non si monta; se il server non risponde si riprova', async () => {
    let up = false;
    const { requests } = fakeInstallation(
      {
        'GET /v1/auth/me': () => (up ? me('guest') : jsonResponse({ detail: 'no' }, 502)),
        'GET /v1/guest': () => jsonResponse(status),
      },
      { signedIn: true },
    );
    void initApiConfig();
    render(<App />);
    await screen.findByText('Il server non risponde.');
    expect(paths(requests).filter((p) => !ALLOWED.test(p))).toEqual([]);
    up = true;
    fireEvent.click(screen.getByRole('button', { name: 'Riprova' }));
    await screen.findByRole('heading', { name: 'Marvino' });
  });
});
