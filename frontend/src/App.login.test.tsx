// L'app intera davanti al login: cosa si vede all'avvio, dopo una sessione finita e dopo «Esci».
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { App } from './App';
import { initApiConfig } from './api/http';
import { jsonResponse } from './test/backend';
import { fakeInstallation, INSTALLATION_KEY, PASSWORD } from './test/installation';

// I componenti caricati a parte si importano qui: la loro prima trasformazione, lenta sotto carico, non conta nelle attese
import './components/settings/SettingsModal';

const ROUTES = {
  'GET /v1/threads': () => jsonResponse([]),
  'GET /v1/proposals': () => jsonResponse({ items: [], total: 0 }),
  'GET /v1/auth/me': () => jsonResponse({ login: true, session_id: 's1', user: { id: 'u1', name: 'anna' }, role: 'admin' }),
  'GET /v1/auth/sessions': () => jsonResponse({ sessions: [] }),
  'GET /v1/auth/keys': () => jsonResponse({ keys: [] }),
  'POST /v1/auth/logout': () => new Response(null, { status: 204 }),
};

beforeEach(() => {
  Element.prototype.scrollIntoView = vi.fn();
  localStorage.clear();
  window.history.replaceState(null, '', '/');
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

const loginPage = () => screen.queryByRole('dialog', { name: 'Accedi' });
const signIn = () => {
  fireEvent.change(screen.getByLabelText('Nome'), { target: { value: 'anna' } });
  fireEvent.change(screen.getByLabelText('Password'), { target: { value: PASSWORD } });
  fireEvent.submit(screen.getByRole('button', { name: 'Entra' }).closest('form')!);
};
const composer = () => screen.getByRole('main', { hidden: true }).querySelector('textarea')!;

describe('avvio con un utente e senza sessione', () => {
  it('mostra il login, senza X-API-Key; entrati, l\'app si carica sulla URL chiesta', async () => {
    window.history.replaceState(null, '', '/progetti?scheda=appunti');
    const { requests, sent } = fakeInstallation(ROUTES);
    void initApiConfig();
    render(<App />);
    await waitFor(() => expect(loginPage()).toBeTruthy());
    expect(screen.queryByRole('main', { hidden: true })).toBeNull();
    const before = sent('GET', '/v1/threads').length;

    signIn();

    await screen.findByRole('navigation', { name: 'Viste' });
    expect(loginPage()).toBeNull();
    expect(window.location.pathname + window.location.search).toBe('/progetti?scheda=appunti');
    await waitFor(() => expect(sent('GET', '/v1/threads').length).toBeGreaterThan(before));
    expect(requests.filter((r) => r.headers.has('X-API-Key'))).toEqual([]);
  });

  it('senza config.json (rete) non compare il login', async () => {
    const { requests } = fakeInstallation(ROUTES, { user: false });
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')));
    void initApiConfig();
    render(<App />);
    await screen.findByRole('navigation', { name: 'Viste' });
    await act(() => new Promise((resolve) => setTimeout(resolve, 50)));
    expect(loginPage()).toBeNull();
    expect(requests).toEqual([]);
  });
});

describe('l\'app aperta quando nasce il primo utente', () => {
  it('arriva al login da sola, tiene la bozza e al rientro rilegge l\'elenco', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const { state, sent } = fakeInstallation(ROUTES, { user: false });
    void initApiConfig();
    render(<App />);
    await waitFor(() => expect(sent('GET', '/v1/proposals').length).toBeGreaterThan(0));
    expect(sent('GET', '/v1/threads')[0].headers.get('X-API-Key')).toBe(INSTALLATION_KEY);
    const draft = composer();
    fireEvent.change(draft, { target: { value: 'una bozza a metà' } });

    state.user = true;
    // Nessun gesto: basta il giro periodico
    await act(() => vi.advanceTimersByTimeAsync(61_000));

    await waitFor(() => expect(loginPage()).toBeTruthy());
    expect(composer()).toBe(draft);
    const before = sent('GET', '/v1/threads').length;
    signIn();
    await waitFor(() => expect(loginPage()).toBeNull());
    expect(composer()).toBe(draft);
    expect(draft.value).toBe('una bozza a metà');
    await waitFor(() => expect(sent('GET', '/v1/threads').length).toBeGreaterThan(before));
  });
});

describe('«Esci»', () => {
  it('smonta l\'app e mostra il login', async () => {
    const { sent } = fakeInstallation(ROUTES, { signedIn: true });
    void initApiConfig();
    render(<App />);
    fireEvent.click(await screen.findByRole('button', { name: /Impostazioni/ }));
    fireEvent.click(await screen.findByRole('tab', { name: 'Accesso' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Esci' }));
    await waitFor(() => expect(loginPage()).toBeTruthy());
    expect(sent('POST', '/v1/auth/logout')).toHaveLength(1);
    expect(screen.queryByRole('main', { hidden: true })).toBeNull();
    expect(screen.queryByRole('tablist', { hidden: true })).toBeNull();
    expect(loginPage()!.textContent).not.toContain('La sessione è finita');
  });
});
