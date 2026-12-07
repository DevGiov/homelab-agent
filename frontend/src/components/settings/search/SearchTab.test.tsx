import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import type { SearchSettings } from '../../../api/settings';
import { jsonResponse, mockBackend, type RecordedRequest } from '../../../test/backend';
import { SearchTab } from './SearchTab';

const base: SearchSettings = {
  enabled: { value: true, source: 'default' },
  monthly_budget_usd: { value: 5, source: 'default' },
  price_per_1000_usd: { value: 5, source: 'default' },
  max_requests_per_second: { value: 1, source: 'default' },
  secrets: { brave_api_key: { set: true, source: 'env' } },
  status: { usage: { month: '2026-12', requests: 42, spend_usd: 0.21, budget_usd: 5, exhausted: false }, problem: null },
  can_store_secrets: true,
};

function setup(opts: { settings?: SearchSettings; patch?: (r: RecordedRequest) => Response } = {}) {
  const backend = mockBackend({
    'GET /v1/settings/search': () => jsonResponse(opts.settings ?? base),
    'PATCH /v1/settings/search': opts.patch ?? (() => jsonResponse(opts.settings ?? base)),
    'POST /v1/settings/search/reset': () => jsonResponse(base),
  });
  render(<SearchTab />);
  return backend;
}

const sent = (requests: RecordedRequest[], method: string, path: string) => requests.filter((r) => r.method === method && r.path === path);
const ready = () => screen.findByTestId('search-card');
const card = () => within(screen.getByTestId('search-card'));

afterEach(cleanup);

describe('scheda Ricerca web', () => {
  it('mostra il consumo del mese e la chiave solo come "impostata"', async () => {
    setup();
    await ready();
    expect(card().getByTestId('brave-usage').textContent).toBe('Questo mese: 42 richieste, $0.21 di $5.00');
    expect(card().getByTestId('secret-brave_api_key').textContent).toBe('impostato (da .env)');
    expect((card().getByLabelText('Chiave API di Brave') as HTMLInputElement).value).toBe('');
    expect((card().getByLabelText('Budget mensile (dollari)') as HTMLInputElement).value).toBe('5');
    expect((card().getByLabelText('Brave attivo') as HTMLInputElement).checked).toBe(true);
  });

  it('con il budget esaurito lo dice', async () => {
    setup({ settings: { ...base, status: { ...base.status, usage: { ...base.status.usage, requests: 1000, spend_usd: 5, exhausted: true } } } });
    await ready();
    expect(card().getByTestId('brave-usage').textContent).toContain('Budget esaurito');
    expect(card().getByTestId('brave-usage').textContent).toContain('1000 richieste, $5.00 di $5.00');
  });

  it('salva budget e chiave in una sola modifica e svuota il campo della chiave', async () => {
    const { requests } = setup();
    await ready();
    fireEvent.change(card().getByLabelText('Budget mensile (dollari)'), { target: { value: '12,5' } });
    const key = card().getByLabelText('Chiave API di Brave') as HTMLInputElement;
    fireEvent.change(key, { target: { value: 'BSA-una-chiave-di-prova' } });
    fireEvent.click(card().getByRole('button', { name: 'Salva la ricerca web' }));
    await waitFor(() => expect(sent(requests, 'PATCH', '/v1/settings/search')).toHaveLength(1));
    expect(sent(requests, 'PATCH', '/v1/settings/search')[0].body).toEqual({
      fields: { monthly_budget_usd: 12.5 },
      secrets: { brave_api_key: 'BSA-una-chiave-di-prova' },
    });
    await waitFor(() => expect(key.value).toBe(''));
  });

  it('un numero fuori intervallo non si salva', async () => {
    const { requests } = setup();
    await ready();
    fireEvent.change(card().getByLabelText('Richieste al secondo al massimo'), { target: { value: '0' } });
    expect(card().getByRole('alert').textContent).toContain('da 0.1 a 50');
    expect(card().getByRole('button', { name: 'Salva la ricerca web' }).hasAttribute('disabled')).toBe(true);
    expect(sent(requests, 'PATCH', '/v1/settings/search')).toHaveLength(0);
  });

  it("l'interruttore salva subito", async () => {
    const { requests } = setup();
    await ready();
    fireEvent.click(card().getByLabelText('Brave attivo'));
    await waitFor(() => expect(sent(requests, 'PATCH', '/v1/settings/search')).toHaveLength(1));
    expect(sent(requests, 'PATCH', '/v1/settings/search')[0].body).toEqual({ fields: { enabled: false } });
  });

  it('"Togli" toglie la chiave della UI; "torna al .env" di un campo manda null', async () => {
    const withUi: SearchSettings = {
      ...base,
      price_per_1000_usd: { value: 3, source: 'ui' },
      secrets: { brave_api_key: { set: true, source: 'ui' } },
    };
    const { requests } = setup({ settings: withUi });
    await ready();
    expect(card().getByTestId('secret-brave_api_key').textContent).toBe('impostato dalla UI');
    fireEvent.click(card().getByRole('button', { name: /Togli la chiave di Brave/ }));
    await waitFor(() => expect(sent(requests, 'PATCH', '/v1/settings/search')).toHaveLength(1));
    await waitFor(() => expect(card().getByRole('button', { name: 'Riporta «Prezzo per 1.000 richieste (dollari)» al .env' }).hasAttribute('disabled')).toBe(false));
    fireEvent.click(card().getByRole('button', { name: 'Riporta «Prezzo per 1.000 richieste (dollari)» al .env' }));
    await waitFor(() => expect(sent(requests, 'PATCH', '/v1/settings/search')).toHaveLength(2));
    const bodies = sent(requests, 'PATCH', '/v1/settings/search').map((r) => r.body);
    expect(bodies).toContainEqual({ secrets: { brave_api_key: null } });
    expect(bodies).toContainEqual({ fields: { price_per_1000_usd: null } });
  });

  it('senza API_SECRET_KEY la chiave non si scrive; senza chiave avverte', async () => {
    setup({ settings: { ...base, can_store_secrets: false, secrets: { brave_api_key: { set: false, source: null } } } });
    await ready();
    expect((card().getByLabelText('Chiave API di Brave') as HTMLInputElement).disabled).toBe(true);
    expect(card().getByText(/senza chiave/)).toBeTruthy();
    expect(card().getByTestId('secret-brave_api_key').textContent).toBe('non impostato');
  });

  it('un errore 422 compare come messaggio, e il ripristino chiede conferma', async () => {
    const { requests } = setup({ patch: () => jsonResponse({ detail: "La chiave di Brave vuole da 8 a 200 caratteri, senza spazi." }, 422) });
    await ready();
    fireEvent.change(card().getByLabelText('Chiave API di Brave'), { target: { value: 'corta' } });
    fireEvent.click(card().getByRole('button', { name: 'Salva la ricerca web' }));
    expect((await screen.findAllByRole('alert')).some((a) => a.textContent?.includes('da 8 a 200 caratteri'))).toBe(true);
    fireEvent.click(card().getByRole('button', { name: 'Ripristina il .env della ricerca web' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Ripristina' }));
    await waitFor(() => expect(sent(requests, 'POST', '/v1/settings/search/reset')).toHaveLength(1));
  });
});
