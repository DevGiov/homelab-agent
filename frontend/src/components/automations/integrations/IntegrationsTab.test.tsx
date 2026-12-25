import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ServiceIntegration } from '../../../api/integrations';
import { jsonResponse, mockBackend } from '../../../test/backend';
import { IntegrationsTab } from './IntegrationsTab';

const mailbox = (id: string, user: string): ServiceIntegration => ({
  id,
  service_type: 'email',
  name: `Email (${user})`,
  status: 'untested',
  config: { imap_host: 'imap.example.com', imap_port: 993, imap_user: user, imap_use_ssl: true },
  secrets: { imap_password: '••••••••' },
  updated_at: '2026-10-15T10:00:00Z',
});

/** Un backend che ricorda ciò che salva ed elimina, come quello vero. */
function setup(initial: ServiceIntegration[] = []) {
  const stored = [...initial];
  const backend = mockBackend(
    {
      'GET /v1/automations/integrations': () => jsonResponse(stored),
      'POST /v1/automations/integrations': ({ body }) => {
        stored.push({ ...body, status: 'untested', secrets: {}, updated_at: '2026-10-15T11:00:00Z' });
        return jsonResponse(body);
      },
    },
    [
      [
        /^\/v1\/automations\/integrations\/[^/]+$/,
        ({ path }) => {
          stored.splice(
            stored.findIndex((i) => path.endsWith(`/${i.id}`)),
            1
          );
          return jsonResponse({ deleted: true });
        },
      ],
    ]
  );
  render(<IntegrationsTab onFeedback={vi.fn()} />);
  const posts = () => backend.requests.filter((r) => r.method === 'POST');
  return { ...backend, stored, posts };
}

const cards = () =>
  screen.getAllByRole('heading', { name: 'Account Email (IMAP)' }).map((h) => h.closest('div.p-5') as HTMLElement);
const field = (card: HTMLElement, placeholder: string) => within(card).getByPlaceholderText(placeholder) as HTMLInputElement;
const address = (card: HTMLElement) => field(card, 'utente@dominio.it');
const add = () => fireEvent.click(screen.getByRole('button', { name: 'Aggiungi una casella' }));
const fill = (card: HTMLElement, user: string) => {
  fireEvent.change(field(card, 'imap.gmail.com o mail.example.com'), { target: { value: 'imap.example.com' } });
  fireEvent.change(address(card), { target: { value: user } });
};
const save = (card: HTMLElement) => fireEvent.click(within(card).getByRole('button', { name: 'Salva Credenziali' }));
const settle = () => act(async () => {});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe('IntegrationsTab, le caselle di posta', () => {
  it('senza caselle mostra una card sola, che si salva come prima casella', async () => {
    const { posts } = setup();
    await settle();

    expect(cards()).toHaveLength(1);
    expect(within(cards()[0]).queryByRole('button', { name: 'Annulla' })).toBeNull();
    expect(within(cards()[0]).getByText(/Con Gmail serve una password per le app/).textContent).toContain('solo OAuth');

    fill(cards()[0], 'prima@example.com');
    save(cards()[0]);
    await waitFor(() => expect(posts()).toHaveLength(1));
    expect(posts()[0].body).toMatchObject({ id: 'email_primary', service_type: 'email', name: 'Email (prima@example.com)' });
  });

  it('mostra una card per ogni casella salvata, anche se la prima non c’è più', async () => {
    setup([mailbox('email_aaaa0001', 'una@example.com'), mailbox('email_aaaa0002', 'due@example.com')]);

    await waitFor(() => expect(cards()).toHaveLength(2));
    expect(cards().map((c) => address(c).value)).toEqual(['una@example.com', 'due@example.com']);
    for (const card of cards()) expect(within(card).getByRole('button', { name: 'Testa Connessione' })).toBeTruthy();
  });

  it('aggiunge una casella con un id nuovo senza toccare quella salvata', async () => {
    const { posts } = setup([mailbox('email_primary', 'una@example.com')]);
    await waitFor(() => expect(address(cards()[0]).value).toBe('una@example.com'));

    add();
    expect(cards()).toHaveLength(2);
    fill(cards()[1], 'due@example.com');
    save(cards()[1]);

    await waitFor(() => expect(posts()).toHaveLength(1));
    expect(posts()[0].body.id).toMatch(/^email_[0-9a-f]{8}$/);
    expect(posts()[0].body.name).toBe('Email (due@example.com)');
    await waitFor(() => expect(within(cards()[1]).getByRole('button', { name: 'Testa Connessione' })).toBeTruthy());
    expect(cards().map((c) => address(c).value)).toEqual(['una@example.com', 'due@example.com']);
  });

  it('una card aggiunta si annulla, e le altre tengono quello che ci è scritto', async () => {
    setup();
    await settle();
    fill(cards()[0], 'a-meta@example.com');

    add();
    add();
    expect(cards()).toHaveLength(3);
    fill(cards()[2], 'terza@example.com');
    fireEvent.click(within(cards()[1]).getByRole('button', { name: 'Annulla' }));

    expect(cards().map((c) => address(c).value)).toEqual(['a-meta@example.com', 'terza@example.com']);
  });

  it('due bozze hanno ciascuna la sua casella SSL', async () => {
    setup();
    await settle();
    add();

    const [first, second] = cards().map((c) => within(c).getByRole('checkbox') as HTMLInputElement);
    expect(first.id).not.toBe(second.id);
  });

  it('una casella aggiunta, salvata e poi eliminata non torna come card vuota', async () => {
    const { stored } = setup([mailbox('email_primary', 'una@example.com')]);
    await waitFor(() => expect(address(cards()[0]).value).toBe('una@example.com'));
    add();
    fill(cards()[1], 'due@example.com');
    save(cards()[1]);
    await waitFor(() => expect(within(cards()[1]).getByTitle('Rimuovi account email')).toBeTruthy());

    fireEvent.click(within(cards()[1]).getByTitle('Rimuovi account email'));
    fireEvent.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Rimuovi' }));

    await waitFor(() => expect(cards()).toHaveLength(1));
    expect(stored.map((i) => i.id)).toEqual(['email_primary']);
  });
});
