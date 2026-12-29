import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { lock, markUsed } from '../../api/access';
import { http, initApiConfig } from '../../api/http';
import { jsonResponse, mockBackend } from '../../test/backend';
import { fakeInstallation, PASSWORD } from '../../test/installation';
import { AuthGate } from './AuthGate';

beforeEach(() => localStorage.clear());
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

const spyLogs = () => (['log', 'info', 'warn', 'error', 'debug'] as const).map((m) => vi.spyOn(console, m));
const nameField = () => screen.getByLabelText('Nome') as HTMLInputElement;
const passwordField = () => screen.getByLabelText('Password') as HTMLInputElement;
const enterButton = () => screen.getByRole('button', { name: 'Entra' }) as HTMLButtonElement;
const flush = () => act(() => vi.advanceTimersByTimeAsync(0));

const fill = (password: string) => {
  fireEvent.change(nameField(), { target: { value: 'anna' } });
  fireEvent.change(passwordField(), { target: { value: password } });
};
const submit = () => fireEvent.submit(enterButton().closest('form')!);

/** La pagina di login su un'installazione con un utente, senza sessione. */
async function atLogin() {
  await initApiConfig();
  render(
    <AuthGate>
      <p>app</p>
    </AuthGate>,
  );
  act(() => lock());
}

describe('pagina di login', () => {
  it('nome e password per il gestore delle password, «Entra» che invia il modulo, e il focus sul nome', async () => {
    fakeInstallation();
    await atLogin();
    expect(screen.queryByText('app')).toBeNull();
    expect(nameField().getAttribute('autocomplete')).toBe('username');
    expect(passwordField().getAttribute('autocomplete')).toBe('current-password');
    expect(passwordField().type).toBe('password');
    // Invio in un campo invia il modulo: il pulsante è il suo submit
    expect(enterButton().type).toBe('submit');
    expect(enterButton().form).toBe(nameField().form);
    expect(enterButton().form).toBe(passwordField().form);
    expect(document.activeElement).toBe(nameField());
    fireEvent.keyDown(nameField(), { key: 'Escape' });
    expect(screen.getByRole('dialog', { name: 'Accedi' })).toBeTruthy();
  });

  it('entra, e la password non finisce in memoria del browser, indirizzo o registri', async () => {
    const logs = spyLogs();
    const { sent } = fakeInstallation();
    await atLogin();
    fill(PASSWORD);
    submit();
    expect(await screen.findByText('app')).toBeTruthy();
    expect(sent('POST', '/v1/auth/login')[0].body).toEqual({ name: 'anna', password: PASSWORD });
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(JSON.stringify({ ...localStorage }) + JSON.stringify({ ...sessionStorage })).not.toContain(PASSWORD);
    expect(window.location.href).not.toContain(PASSWORD);
    expect(document.body.innerHTML).not.toContain(PASSWORD);
    expect(JSON.stringify(logs.flatMap((l) => l.mock.calls))).not.toContain(PASSWORD);
  });

  it('password sbagliata: una riga di errore, un tentativo solo', async () => {
    const { sent } = fakeInstallation();
    await atLogin();
    fill('sbagliata-di-sicuro');
    submit();
    expect((await screen.findByRole('alert')).textContent).toBe('Nome o password sbagliati.');
    expect(sent('POST', '/v1/auth/login')).toHaveLength(1);
    expect(enterButton().disabled).toBe(false);
    expect(screen.queryByText('app')).toBeNull();
  });

  it('il backend irraggiungibile si legge nella riga di errore', async () => {
    mockBackend({ 'POST /v1/auth/login': () => Promise.reject(new TypeError('Failed to fetch')) });
    await atLogin();
    fill(PASSWORD);
    submit();
    expect((await screen.findByRole('alert')).textContent).toBe('Backend non raggiungibile');
  });

  it.each([
    ['wait', 'Troppi tentativi: riprova tra 30 secondi.', /riprova tra 20 secondi/],
    ['busy', 'Troppi accessi insieme, aspetta un momento.', /aspetta un momento\. \(20 s\)/],
  ])('429 %s: il messaggio del server con i secondi che scendono e «Entra» spento', async (code, message, after10) => {
    vi.useFakeTimers();
    let calls = 0;
    mockBackend({
      'POST /v1/auth/login': () => {
        calls += 1;
        return new Response(JSON.stringify({ detail: { code, message } }), { status: 429, headers: { 'Retry-After': '30' } });
      },
    });
    await atLogin();
    fill(PASSWORD);
    submit();
    await flush();
    const line = () => screen.queryByTestId('login-error')?.textContent ?? '';
    expect(line()).toMatch(/30/);
    expect(enterButton().disabled).toBe(true);
    await act(() => vi.advanceTimersByTimeAsync(10_000));
    expect(line()).toMatch(after10);
    expect(enterButton().disabled).toBe(true);
    // Invio mentre si aspetta non tenta
    submit();
    await flush();
    expect(calls).toBe(1);
    await act(() => vi.advanceTimersByTimeAsync(20_500));
    expect(screen.queryByTestId('login-error')).toBeNull();
    expect(enterButton().disabled).toBe(false);
  });
});

/** Un'app con una bozza e una finestra sua, come il modale delle impostazioni nel `body`. */
function Draft() {
  const [text, setText] = useState('');
  return <textarea aria-label="Messaggio" value={text} onChange={(e) => setText(e.target.value)} />;
}

describe('sessione finita con l\'app aperta', () => {
  it('copre l\'app senza smontarla, la rende inerte e al rientro ridà la bozza e il focus', async () => {
    const { state } = fakeInstallation({ 'GET /v1/threads': () => jsonResponse([]) }, { signedIn: true });
    await initApiConfig();
    const { container } = render(
      <AuthGate>
        <Draft />
      </AuthGate>,
    );
    const other = document.body.appendChild(document.createElement('div'));
    // Con un utente l'app si monta quando si sa chi è entrato
    const draft = (await screen.findByLabelText('Messaggio')) as HTMLTextAreaElement;
    fireEvent.change(draft, { target: { value: 'una bozza a metà' } });
    draft.focus();
    markUsed();
    state.signedIn = false;

    await act(async () => void (await http.get('/threads').catch(() => {})));

    expect(screen.getByRole('dialog', { name: 'Accedi' }).textContent).toContain('La sessione è finita');
    expect(screen.getByLabelText('Messaggio')).toBe(draft);
    expect(container.hasAttribute('inert')).toBe(true);
    expect(other.hasAttribute('inert')).toBe(true);
    expect(screen.getByRole('dialog').closest('[inert]')).toBeNull();

    fill(PASSWORD);
    submit();
    await vi.waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(draft.value).toBe('una bozza a metà');
    expect(container.hasAttribute('inert')).toBe(false);
    expect(other.hasAttribute('inert')).toBe(false);
    expect(document.activeElement).toBe(draft);
    other.remove();
  });
});
