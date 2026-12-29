// Il nome dell'assistente (sezione `assistant`) dove l'interfaccia lo chiama, e quello neutro senza
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { App } from './App';
import { jsonResponse, mockBackend } from './test/backend';

function setup(name: string) {
  const saved = { name: { value: name, source: 'ui' }, persona: { value: '', source: 'default' } };
  const backend = mockBackend({
    'GET /v1/threads': () => jsonResponse([]),
    'GET /v1/health': () => jsonResponse({ status: 'ok' }),
    'GET /v1/settings/assistant': () => jsonResponse(saved),
  });
  render(<App />);
  return { ...backend, saved };
}

const sidebar = () => screen.getByRole('complementary', { name: 'Barra laterale' });
const shows = async (name: string) => {
  await waitFor(() => expect(document.title).toBe(`Nuova conversazione · ${name}`));
  expect(screen.getByRole('heading', { level: 1, name })).toBeTruthy();
  // Intestazione e piè di pagina della barra laterale, titolo della chat vuota, riga sotto il titolo della chat
  expect(within(sidebar()).getAllByText(name)).toHaveLength(2);
  expect(screen.getByRole('heading', { level: 3, name })).toBeTruthy();
  expect(screen.getByRole('heading', { level: 2 }).nextElementSibling?.textContent).toBe(name);
  expect(document.body.textContent).not.toMatch(/Main.Agent|homelab-dev/);
};

beforeEach(() => {
  Element.prototype.scrollIntoView = vi.fn();
  vi.spyOn(console, 'warn').mockImplementation(() => {});
  window.history.replaceState(null, '', '/');
});
afterEach(cleanup);

describe('App: il nome dell\'assistente', () => {
  it('il nome scelto è quello che l\'interfaccia mostra', async () => {
    setup('Ada');
    await shows('Ada');
  });

  it('senza un nome resta «Assistente»', async () => {
    const { requests } = setup('');
    await waitFor(() => expect(requests.some((r) => r.path === '/v1/settings/assistant')).toBe(true));
    await shows('Assistente');
  });

  it('chiudendo le impostazioni il nome si rilegge', async () => {
    const { saved } = setup('Ada');
    await shows('Ada');
    fireEvent.click(screen.getByTitle(/^Impostazioni/));
    saved.name.value = 'Bea';
    fireEvent.click(await screen.findByRole('button', { name: 'Chiudi' }, { timeout: 5000 }));
    await shows('Bea');
  });
});
