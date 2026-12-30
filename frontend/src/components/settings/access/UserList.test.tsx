// La sezione «Utenti» di Impostazioni > Accesso (docs/users/U4_ROLES_CONTRACT.md, 4 e 5).
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Account } from '../../../api/auth';
import type { RoleInfo } from '../../../api/roles';
import { jsonResponse, mockBackend } from '../../../test/backend';
import { UsersSection } from './UsersSection';

afterEach(cleanup);

const role = (id: string, label: string): RoleInfo => ({
  id, label, builtin: id === 'admin' || id === 'guest', users: 0, tools: {},
  turns_per_day: 30, turn_seconds: 120, max_input_chars: 2000, max_answer_tokens: 2048, keep_days: 0, telegram: false, alongside: false,
});
const ROLES = [role('admin', 'Amministratore'), role('guest', 'Ospite'), role('r_ab12', 'Famiglia')];

const account = (over: Partial<Account>): Account => ({
  id: 'g1', name: 'Bea', role: 'guest', role_label: 'Ospite', expires_at: null, expired: false, last_access_at: null, turns_today: 0, ...over,
});
const ADA = account({ id: 'a1', name: 'Ada', role: 'admin', role_label: 'Amministratore' });

function setup(users: Account[] = [ADA, account({})], put?: () => Response, taken?: () => Response) {
  const data = { users };
  const notify = vi.fn();
  const backend = mockBackend({
    'GET /v1/auth/users': () => jsonResponse({ users: data.users }),
    'GET /v1/roles': () => jsonResponse({ roles: ROLES, tools: [] }),
    'POST /v1/auth/users': (req) => {
      if (taken) return taken();
      data.users = [...data.users, account({ id: 'g2', name: req.body.name })];
      return jsonResponse({ user: data.users.at(-1) }, 201);
    },
    'PUT /v1/auth/users/g1/role': (req) => {
      if (put) return put();
      data.users = data.users.map((u) => (u.id === 'g1' ? { ...u, role: req.body.role, role_label: 'Famiglia' } : u));
      return jsonResponse({ user: data.users[1] });
    },
    'PUT /v1/auth/users/g1/game-name': (req) => {
      if (taken) return taken();
      data.users = data.users.map((u) => (u.id === 'g1' ? { ...u, game_name: req.body.game_name } : u));
      return jsonResponse({ user: data.users[1] });
    },
    'DELETE /v1/auth/users/g1/telegram': () => {
      data.users = data.users.map((u) => (u.id === 'g1' ? { ...u, telegram: false } : u));
      return new Response(null, { status: 204 });
    },
    'POST /v1/auth/users/g1/password': () => new Response(null, { status: 204 }),
    'DELETE /v1/auth/users/g1': () => {
      data.users = data.users.filter((u) => u.id !== 'g1');
      return new Response(null, { status: 204 });
    },
  });
  render(<UsersSection notify={notify} />);
  const sent = (method: string) => backend.requests.filter((r) => r.method === method);
  return { notify, sent };
}

const users = () => within(screen.getByRole('region', { name: 'Utenti' }));
const addForm = () => within(screen.getByRole('form', { name: 'Aggiungi un utente' }));
const fill = (label: string | RegExp, value: string) => fireEvent.change(addForm().getByLabelText(label), { target: { value } });
/** I ruoli sono arrivati quando il modulo li propone. */
const loaded = () => waitFor(() => expect(addForm().getByRole('option', { name: 'Famiglia' })).toBeTruthy());

describe('utenti', () => {
  it('elenca tutti quelli che non sono amministratori, con ruolo, scadenza, ultimo accesso e messaggi di oggi', async () => {
    setup([
      ADA,
      account({}),
      account({ id: 'g3', name: 'Carlo', role: 'r_ab12', role_label: 'Famiglia', expires_at: '2020-01-01T00:00:00Z', expired: true, turns_today: 3 }),
    ]);
    const bea = await screen.findByTestId('user-g1');
    expect(bea.textContent).toContain('Ospite · Senza scadenza · mai entrato · messaggi di oggi: 0');
    const carlo = screen.getByTestId('user-g3');
    expect(carlo.textContent).toContain('Famiglia · Scaduto');
    expect(screen.queryByTestId('user-a1')).toBeNull();
  });

  it.each([
    ['1', 1],
    ['7', 7],
    ['30', 30],
    ['', null],
  ])('aggiunge un utente con la durata scelta (%s), come ospite se non si sceglie altro', async (value, days) => {
    const { sent } = setup();
    await loaded();
    fill("Nome dell'utente", ' Dino ');
    fill(/^Password \(/, 'password-inventata');
    fill('Durata', value);
    fireEvent.click(addForm().getByRole('button', { name: 'Aggiungi un utente' }));
    await screen.findByTestId('user-g2');
    expect(sent('POST')[0].body).toEqual({ name: 'Dino', password: 'password-inventata', expires_in_days: days, role: 'guest' });
  });

  it('il ruolo si sceglie alla creazione, e non c\'è quello di amministratore', async () => {
    const { sent } = setup();
    await loaded();
    expect(addForm().queryByRole('option', { name: 'Amministratore' })).toBeNull();
    fill("Nome dell'utente", 'Dino');
    fill(/^Password \(/, 'password-inventata');
    fill('Ruolo', 'r_ab12');
    fireEvent.click(addForm().getByRole('button', { name: 'Aggiungi un utente' }));
    await screen.findByTestId('user-g2');
    expect(sent('POST')[0].body.role).toBe('r_ab12');
  });

  it('di partenza dura un giorno, e una password corta non parte', async () => {
    const { sent, notify } = setup();
    await loaded();
    expect((addForm().getByLabelText('Durata') as HTMLSelectElement).value).toBe('1');
    fill("Nome dell'utente", 'Dino');
    fill(/^Password \(/, 'corta');
    fireEvent.click(addForm().getByRole('button', { name: 'Aggiungi un utente' }));
    expect(notify).toHaveBeenCalledWith('error', 'La password deve avere almeno 10 caratteri.');
    expect(sent('POST')).toEqual([]);
  });

  it('il ruolo si cambia solo con il pulsante, e poi si vede quello nuovo', async () => {
    const { sent } = setup();
    await loaded();
    const select = users().getByLabelText('Ruolo di Bea') as HTMLSelectElement;
    expect(users().queryByRole('button', { name: 'Cambia ruolo' })).toBeNull();
    fireEvent.change(select, { target: { value: 'r_ab12' } });
    expect(sent('PUT')).toEqual([]);
    fireEvent.click(users().getByRole('button', { name: 'Cambia ruolo' }));
    await waitFor(() => expect(screen.getByTestId('user-g1').textContent).toContain('Famiglia · Senza scadenza'));
    expect(sent('PUT')[0]).toMatchObject({ path: '/v1/auth/users/g1/role', body: { role: 'r_ab12' } });
    expect(users().queryByRole('button', { name: 'Cambia ruolo' })).toBeNull();
  });

  it.each([
    ['bad_role', 422, "Quel ruolo non si può dare: forse non c'è più."],
    ['not_found', 404, "Quell'utente non c'è più."],
  ])('il rifiuto %s si legge in parole', async (code, status, message) => {
    const { notify } = setup(undefined, () => jsonResponse({ detail: { code } }, status));
    await loaded();
    fireEvent.change(users().getByLabelText('Ruolo di Bea'), { target: { value: 'r_ab12' } });
    fireEvent.click(users().getByRole('button', { name: 'Cambia ruolo' }));
    await waitFor(() => expect(notify).toHaveBeenCalledWith('error', message));
  });

  it('cambia la password', async () => {
    const { sent } = setup();
    fireEvent.click(await screen.findByRole('button', { name: 'Cambia password di Bea' }));
    fireEvent.change(screen.getByLabelText('Password nuova per Bea'), { target: { value: 'un-altra-inventata' } });
    fireEvent.click(screen.getByRole('button', { name: 'Salva' }));
    await waitFor(() => expect(screen.queryByLabelText('Password nuova per Bea')).toBeNull());
    expect(sent('POST')[0]).toMatchObject({ path: '/v1/auth/users/g1/password', body: { password: 'un-altra-inventata' } });
  });

  it('elimina solo dopo la conferma, che dice che se ne vanno anche le conversazioni', async () => {
    const { sent } = setup();
    fireEvent.click(await screen.findByRole('button', { name: 'Elimina Bea' }));
    expect(screen.getByRole('alertdialog').textContent).toContain('anche le sue conversazioni');
    fireEvent.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Annulla' }));
    expect(sent('DELETE')).toEqual([]);
    fireEvent.click(screen.getByRole('button', { name: 'Elimina Bea' }));
    fireEvent.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Elimina' }));
    await screen.findByText("Non c'è ancora nessun altro utente.");
    expect(sent('DELETE')).toHaveLength(1);
  });

  it.each([
    ['non collegato', false],
    ['un server che non ne parla', undefined],
  ])('Telegram %s: non se ne parla', async (_, telegram) => {
    setup([ADA, account({ telegram })]);
    expect((await screen.findByTestId('user-g1')).textContent).not.toContain('Telegram');
    expect(screen.queryByRole('button', { name: /Scollega/ })).toBeNull();
  });

  it('il Telegram collegato si scollega dopo la conferma', async () => {
    const { sent, notify } = setup([ADA, account({ telegram: true })]);
    const press = () => fireEvent.click(screen.getByRole('button', { name: 'Scollega il Telegram di Bea' }));
    expect((await screen.findByTestId('user-g1')).textContent).toContain('Telegram collegato');
    press();
    fireEvent.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Annulla' }));
    expect(sent('DELETE')).toEqual([]);
    press();
    fireEvent.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Scollega' }));
    await waitFor(() => expect(screen.getByTestId('user-g1').textContent).not.toContain('Telegram'));
    expect(sent('DELETE').map((r) => r.path)).toEqual(['/v1/auth/users/g1/telegram']);
    expect(notify).toHaveBeenCalledWith('success', 'Telegram scollegato.');
  });
});

describe('nome di gioco (docs/users/U6_FIXED_ARGS_CONTRACT.md)', () => {
  const GAME = /^Nome di gioco \(/;
  const BAD = 'Solo lettere, cifre e _, al massimo 32 caratteri. Chi gioca da Bedrock ha un punto davanti.';
  const TAKEN = 'Quel nome di gioco è di un altro utente.';
  const taken = () => jsonResponse({ detail: { code: 'name_taken', message: TAKEN } }, 409);
  const create = (game: string) => {
    fill("Nome dell'utente", 'Dino');
    fill(/^Password \(/, 'password-inventata');
    fill(GAME, game);
    fireEvent.click(addForm().getByRole('button', { name: 'Aggiungi un utente' }));
  };
  const opener = () => screen.getByRole('button', { name: 'Cambia il nome di gioco di Bea' }) as HTMLButtonElement;
  const open = async () => {
    await screen.findByTestId('user-g1');
    fireEvent.click(opener());
    return screen.getByLabelText('Nome di gioco di Bea') as HTMLInputElement;
  };
  const write = (field: HTMLInputElement, value: string) => fireEvent.change(field, { target: { value } });
  const submit = () => fireEvent.click(screen.getByRole('button', { name: 'Salva' }));
  const described = (field: HTMLElement) => document.getElementById(field.getAttribute('aria-describedby') ?? '')?.textContent;

  it.each([
    ['nessuno', null],
    ['un server che non ne parla', undefined],
  ])('%s: la riga non ne parla', async (_, game_name) => {
    setup([ADA, account({ game_name })]);
    expect((await screen.findByTestId('user-g1')).textContent).not.toContain('nome di gioco:');
  });

  it('chi lo ha lo mostra nella riga', async () => {
    setup([ADA, account({ game_name: 'Bea_99' })]);
    expect((await screen.findByTestId('user-g1')).textContent).toContain('nome di gioco: Bea_99');
  });

  it('alla creazione parte senza spazi attorno, e il campo si svuota', async () => {
    const { sent } = setup();
    await loaded();
    create(` ${'D'.repeat(32)} `);
    await screen.findByTestId('user-g2');
    expect(sent('POST')[0].body.game_name).toBe('D'.repeat(32));
    await waitFor(() => expect((addForm().getByLabelText(GAME) as HTMLInputElement).value).toBe(''));
  });

  it.each(['due parole', 'trattino-no', 'così', '..due', 'x'.repeat(33)])('alla creazione «%s» non parte, e si dice accanto al campo', async (game) => {
    const { sent, notify } = setup();
    await loaded();
    create(game);
    const field = addForm().getByLabelText(GAME);
    expect(addForm().getByRole('alert').textContent).toBe(BAD);
    expect(field.getAttribute('aria-invalid')).toBe('true');
    expect(described(field)).toBe(BAD);
    expect(sent('POST')).toEqual([]);
    expect(notify).not.toHaveBeenCalled();
    write(field as HTMLInputElement, 'Dino_1');
    expect(addForm().queryByRole('alert')).toBeNull();
  });

  it('alla creazione il nome di un altro si dice accanto al campo, e ciò che si è scritto resta', async () => {
    const { notify } = setup(undefined, undefined, taken);
    await loaded();
    create('Bea_99');
    expect((await addForm().findByRole('alert')).textContent).toBe(TAKEN);
    const field = addForm().getByLabelText(GAME) as HTMLInputElement;
    expect(described(field)).toBe(TAKEN);
    expect(field.value).toBe('Bea_99');
    expect((addForm().getByLabelText("Nome dell'utente") as HTMLInputElement).value).toBe('Dino');
    expect(notify).not.toHaveBeenCalled();
  });

  it('un altro rifiuto alla creazione si legge come prima', async () => {
    const { notify } = setup(undefined, undefined, () => jsonResponse({ detail: { code: 'exists', message: "C'è già un utente con questo nome." } }, 409));
    await loaded();
    create('Dino_1');
    await waitFor(() => expect(notify).toHaveBeenCalledWith('error', "C'è già un utente con questo nome."));
    expect(addForm().queryByRole('alert')).toBeNull();
  });

  it('si cambia con il pulsante, partendo da quello che c\'è, e il focus torna al pulsante', async () => {
    const { sent, notify } = setup([ADA, account({ game_name: 'Bea_99' })]);
    const field = await open();
    expect(document.activeElement).toBe(field);
    expect(field.value).toBe('Bea_99');
    expect(field.maxLength).toBe(33);
    expect(opener().getAttribute('aria-expanded')).toBe('true');
    write(field, ' Ape_7 ');
    submit();
    await waitFor(() => expect(screen.queryByLabelText('Nome di gioco di Bea')).toBeNull());
    expect(sent('PUT').map((r) => [r.path, r.body])).toEqual([['/v1/auth/users/g1/game-name', { game_name: 'Ape_7' }]]);
    expect(screen.getByTestId('user-g1').textContent).toContain('nome di gioco: Ape_7');
    expect(notify).toHaveBeenCalledWith('success', 'Nome di gioco salvato.');
    await waitFor(() => expect(document.activeElement).toBe(opener()));
  });

  it('lasciato vuoto si toglie', async () => {
    const { sent, notify } = setup([ADA, account({ game_name: 'Bea_99' })]);
    write(await open(), '  ');
    submit();
    await waitFor(() => expect(sent('PUT')).toHaveLength(1));
    expect(sent('PUT')[0].body).toEqual({ game_name: null });
    await waitFor(() => expect(screen.getByTestId('user-g1').textContent).not.toContain('nome di gioco:'));
    expect(notify).toHaveBeenCalledWith('success', 'Nome di gioco tolto.');
  });

  it('uno non valido non parte, e richiudendo il modulo l\'errore se ne va', async () => {
    const { sent } = setup();
    const field = await open();
    write(field, 'due parole');
    submit();
    expect(screen.getByRole('alert').textContent).toBe(BAD);
    expect(described(field)).toBe(BAD);
    expect(sent('PUT')).toEqual([]);
    fireEvent.click(opener());
    expect(screen.queryByLabelText('Nome di gioco di Bea')).toBeNull();
    fireEvent.click(opener());
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('il nome di un altro si dice accanto al campo, che resta aperto', async () => {
    const { notify } = setup(undefined, undefined, taken);
    const field = await open();
    write(field, 'Carlo');
    submit();
    expect((await screen.findByRole('alert')).textContent).toBe(TAKEN);
    expect(described(screen.getByLabelText('Nome di gioco di Bea'))).toBe(TAKEN);
    expect((screen.getByLabelText('Nome di gioco di Bea') as HTMLInputElement).value).toBe('Carlo');
    expect(screen.getAllByRole('alert')).toHaveLength(1);
    expect(notify).not.toHaveBeenCalled();
    write(screen.getByLabelText('Nome di gioco di Bea') as HTMLInputElement, 'Carlo2');
    expect(screen.queryByRole('alert')).toBeNull();
  });
});
