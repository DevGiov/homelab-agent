import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it } from 'vitest';
import { http, initApiConfig } from '../../api/http';
import { jsonResponse, mockBackend } from '../../test/backend';
import { AuthGate } from './AuthGate';

beforeEach(() => localStorage.clear());
afterEach(cleanup);

it("un ospite che entra sopra l'app dell'amministratore non la vede, nemmeno se non si sa ancora chi è", async () => {
  let entered = true;
  let guest = false;
  const refused = () => jsonResponse({ detail: { code: 'login_required', message: 'Serve un accesso.' } }, 401);
  mockBackend({
    'GET /config.json': () => jsonResponse({ login: true }),
    'GET /v1/auth/me': () => (guest ? jsonResponse({ detail: 'giù' }, 502) : entered ? jsonResponse({ login: true, session_id: 's', user: { id: 'u', name: 'Ada' }, role: 'admin' }) : refused()),
    'GET /v1/threads': () => (entered ? jsonResponse([]) : refused()),
    'POST /v1/auth/login': () => {
      guest = true;
      return jsonResponse({});
    },
  });
  await initApiConfig();
  render(
    <AuthGate>
      <p>conversazioni private</p>
    </AuthGate>,
  );
  await screen.findByText('conversazioni private');
  await http.get('/threads');
  entered = false;
  await act(async () => void (await http.get('/threads').catch(() => {})));
  fireEvent.change(await screen.findByLabelText('Nome'), { target: { value: 'ospite' } });
  fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'una password lunga' } });
  fireEvent.submit(screen.getByRole('button', { name: 'Entra' }).closest('form')!);
  await screen.findByText(/Il server non risponde/, {}, { timeout: 5000 });
  expect(screen.queryByText('conversazioni private')).toBeNull();
});
