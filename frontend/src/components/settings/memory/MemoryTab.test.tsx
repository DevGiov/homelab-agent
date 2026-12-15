import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import type { MemorySettings } from '../../../api/settings';
import { jsonResponse, mockBackend, type RecordedRequest } from '../../../test/backend';
import { MemoryTab } from './MemoryTab';

const base: MemorySettings = {
  autocompact: { value: true, source: 'default' },
  autocompact_threshold: { value: 0.8, source: 'default' },
  can_store_secrets: true,
};

function setup(initial: MemorySettings = base, patch?: (r: RecordedRequest) => Response) {
  const backend = mockBackend({
    'GET /v1/settings/memory': () => jsonResponse(initial),
    'PATCH /v1/settings/memory': patch ?? (() => jsonResponse(initial)),
    'POST /v1/settings/memory/reset': () => jsonResponse(base),
  });
  render(<MemoryTab />);
  return backend;
}

const card = async () => within(await screen.findByTestId('memory-card'));
const patches = (requests: RecordedRequest[]) => requests.filter((r) => r.method === 'PATCH');

afterEach(cleanup);

describe('scheda Memoria', () => {
  it('mostra i valori: accesa, 80%, e da dove vengono', async () => {
    setup();
    const c = await card();
    expect((c.getByRole('checkbox', { name: 'Compatta da sola' }) as HTMLInputElement).checked).toBe(true);
    expect((c.getByLabelText('Soglia (quota della finestra)') as HTMLInputElement).value).toBe('80');
    expect(c.getByTestId('origin-autocompact').textContent).toContain('predefinito');
    expect(c.getByTestId('origin-autocompact_threshold').textContent).toContain('predefinito');
  });

  it("l'interruttore salva subito, con il solo campo cambiato", async () => {
    const { requests } = setup(base, () => jsonResponse({ ...base, autocompact: { value: false, source: 'ui' } }));
    const c = await card();
    fireEvent.click(c.getByRole('checkbox', { name: 'Compatta da sola' }));
    await waitFor(() => expect(patches(requests)).toHaveLength(1));
    expect(patches(requests)[0].body).toEqual({ fields: { autocompact: false } });
    await waitFor(() => expect(screen.getByRole('status').textContent).toContain('spenta'));
    expect(c.getByTestId('origin-autocompact').textContent).toContain('dalla UI');
  });

  it('la soglia si scrive in percentuale e si salva come quota', async () => {
    const { requests } = setup(base, () => jsonResponse({ ...base, autocompact_threshold: { value: 0.9, source: 'ui' } }));
    const c = await card();
    const input = c.getByLabelText('Soglia (quota della finestra)');
    const save = c.getByRole('button', { name: 'Salva la soglia' }) as HTMLButtonElement;
    expect(save.disabled).toBe(true);
    fireEvent.change(input, { target: { value: '90' } });
    expect(save.disabled).toBe(false);
    fireEvent.click(save);
    await waitFor(() => expect(patches(requests)).toHaveLength(1));
    expect(patches(requests)[0].body).toEqual({ fields: { autocompact_threshold: 0.9 } });
  });

  it.each(['49', '96', '8.5', 'abc', ''])('la soglia "%s" non si salva', async (value) => {
    const { requests } = setup();
    const c = await card();
    fireEvent.change(c.getByLabelText('Soglia (quota della finestra)'), { target: { value } });
    expect(c.getByRole('alert').textContent).toContain('da 50 a 95');
    expect((c.getByRole('button', { name: 'Salva la soglia' }) as HTMLButtonElement).disabled).toBe(true);
    expect(patches(requests)).toHaveLength(0);
  });

  it('gli estremi 50 e 95 valgono', async () => {
    setup();
    const c = await card();
    for (const value of ['50', '95']) {
      fireEvent.change(c.getByLabelText('Soglia (quota della finestra)'), { target: { value } });
      expect(c.queryByRole('alert')).toBeNull();
      expect((c.getByRole('button', { name: 'Salva la soglia' }) as HTMLButtonElement).disabled).toBe(false);
    }
  });

  it('un campo cambiato dalla UI torna al .env; «Ripristina» chiede conferma', async () => {
    const ui: MemorySettings = { ...base, autocompact_threshold: { value: 0.6, source: 'ui' } };
    const { requests } = setup(ui);
    const c = await card();
    fireEvent.click(c.getByRole('button', { name: /Riporta «Soglia/ }));
    await waitFor(() => expect(patches(requests)[0]?.body).toEqual({ fields: { autocompact_threshold: null } }));
    fireEvent.click(c.getByRole('button', { name: 'Ripristina il .env della memoria' }));
    const dialog = await screen.findByRole('alertdialog');
    expect(requests.some((r) => r.path.endsWith('/reset'))).toBe(false);
    fireEvent.click(within(dialog).getByRole('button', { name: 'Ripristina' }));
    await waitFor(() => expect(requests.some((r) => r.method === 'POST' && r.path === '/v1/settings/memory/reset')).toBe(true));
  });

  it('un errore del backend si mostra', async () => {
    setup(base, () => jsonResponse({ detail: { code: 'invalid', message: "'autocompact_threshold' vuole un numero tra 0.5 e 0.95." } }, 422));
    const c = await card();
    fireEvent.click(c.getByRole('checkbox', { name: 'Compatta da sola' }));
    await waitFor(() => expect(screen.getByRole('alert').textContent).toContain('0.5'));
  });
});
