// La sezione «Ospiti» di Impostazioni > Accesso (docs/users/U3_GUEST_CONTRACT.md, 6).
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Account } from '../../../api/auth';
import { jsonResponse, mockBackend } from '../../../test/backend';
import { GuestList } from './GuestList';

afterEach(cleanup);

const account = (over: Partial<Account>): Account => ({
  id: 'g1', name: 'Bea', role: 'guest', expires_at: null, expired: false, last_access_at: null, turns_today: 0, ...over,
});

function setup(users: Account[] = [account({ id: 'a1', name: 'Ada', role: 'admin' }), account({})]) {
  const data = { users };
  const notify = vi.fn();
  const backend = mockBackend({
    'GET /v1/auth/users': () => jsonResponse({ users: data.users }),
    'POST /v1/auth/users': (req) => {
      data.users = [...data.users, account({ id: 'g2', name: req.body.name })];
      return jsonResponse({ user: data.users.at(-1) }, 201);
    },
    'POST /v1/auth/users/g1/password': () => new Response(null, { status: 204 }),
    'DELETE /v1/auth/users/g1': () => {
      data.users = data.users.filter((u) => u.id !== 'g1');
      return new Response(null, { status: 204 });
    },
  });
  render(<GuestList notify={notify} />);
  const sent = (method: string) => backend.requests.filter((r) => r.method === method);
  return { notify, sent };
}

const fill = (label: string | RegExp, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });

describe('ospiti', () => {
  it('elenca solo gli ospiti, con scadenza, ultimo accesso e messaggi di oggi', async () => {
    setup([account({ id: 'a1', name: 'Ada', role: 'admin' }), account({}), account({ id: 'g3', name: 'Carlo', expires_at: '2020-01-01T00:00:00Z', expired: true, turns_today: 3 })]);
    const bea = await screen.findByTestId('guest-g1');
    expect(bea.textContent).toContain('Senza scadenza · mai entrato · messaggi di oggi: 0');
    expect(screen.getByTestId('guest-g3').textContent).toContain('Scaduto');
    expect(screen.queryByTestId('guest-a1')).toBeNull();
  });

  it.each([
    ['1', 1],
    ['7', 7],
    ['30', 30],
    ['', null],
  ])('aggiunge un ospite con la durata scelta (%s)', async (value, days) => {
    const { sent } = setup();
    fill("Nome dell'ospite", ' Dino ');
    fill(/^Password \(/, 'password-inventata');
    fill('Durata', value);
    fireEvent.click(screen.getByRole('button', { name: 'Aggiungi un ospite' }));
    await screen.findByTestId('guest-g2');
    expect(sent('POST')[0].body).toEqual({ name: 'Dino', password: 'password-inventata', expires_in_days: days });
  });

  it('di partenza dura un giorno, e una password corta non parte', async () => {
    const { sent, notify } = setup();
    expect((screen.getByLabelText('Durata') as HTMLSelectElement).value).toBe('1');
    fill("Nome dell'ospite", 'Dino');
    fill(/^Password \(/, 'corta');
    fireEvent.click(screen.getByRole('button', { name: 'Aggiungi un ospite' }));
    expect(notify).toHaveBeenCalledWith('error', 'La password deve avere almeno 10 caratteri.');
    expect(sent('POST')).toEqual([]);
  });

  it('cambia la password', async () => {
    const { sent } = setup();
    fireEvent.click(await screen.findByRole('button', { name: 'Cambia password di Bea' }));
    fill('Password nuova per Bea', 'un-altra-inventata');
    fireEvent.click(screen.getByRole('button', { name: 'Salva' }));
    await waitFor(() => expect(screen.queryByLabelText('Password nuova per Bea')).toBeNull());
    expect(sent('POST')[0]).toMatchObject({ path: '/v1/auth/users/g1/password', body: { password: 'un-altra-inventata' } });
  });

  it('elimina solo dopo la conferma', async () => {
    const { sent } = setup();
    fireEvent.click(await screen.findByRole('button', { name: 'Elimina Bea' }));
    fireEvent.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Annulla' }));
    expect(sent('DELETE')).toEqual([]);
    fireEvent.click(screen.getByRole('button', { name: 'Elimina Bea' }));
    fireEvent.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Elimina' }));
    await screen.findByText("Non c'è ancora nessun ospite.");
    expect(sent('DELETE')).toHaveLength(1);
  });
});
