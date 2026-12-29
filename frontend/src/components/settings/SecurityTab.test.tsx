import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { jsonResponse, mockBackend } from '../../test/backend';
import { SecurityTab } from './SecurityTab';

beforeEach(() => {
  localStorage.clear();
  mockBackend({
    'GET /v1/permissions': () => jsonResponse({ always: [], session: {} }),
    'GET /v1/security/allowed-hosts': () => jsonResponse({ hosts: [], defaults: [] }),
    'GET /v1/security/flows': () => jsonResponse({ hours: 168, destinations: [], recent: [] }),
    'GET /v1/settings/auto_mode': () =>
      jsonResponse({
        phase: { value: 'shadow', source: 'default' },
        classes: { value: {}, source: 'default' },
        rules: { value: '', source: 'default' },
        trials: { value: {}, source: 'default' },
        max_auto_per_turn: { value: 10, source: 'default' },
        max_auto_per_run: { value: 20, source: 'default' },
        denials_before_asking: { value: 3, source: 'default' },
        timeout_s: { value: 30, source: 'default' },
        status: { catalog: [], trials: [] },
      }),
    'GET /v1/security/auto-decisions': () =>
      jsonResponse({ summary: { reviewed: 0, approved: 0, denied: 0, asked: 0, by_class: {} }, comparison: { compared: 0, agree: 0, reviewer_approved_user_denied: 0, reviewer_denied_user_approved: 0 }, recent: [], trials: {} }),
  });
});
afterEach(cleanup);

describe('Impostazioni > Sicurezza', () => {
  it('offre Auto, selezionata per default, con la sua descrizione', async () => {
    render(<SecurityTab />);
    const card = screen.getByText('Auto', { selector: 'span' }).closest('div[class*="cursor-pointer"]') as HTMLElement;
    expect(card.textContent).toContain('Un revisore (lo stesso modello della chat) decide le conferme: approva, rifiuta o chiede a te.');
    expect(card.className).toContain('ring-sky-500');
    expect(screen.getByText('Bilanciata')).toBeTruthy();
    await screen.findByTestId('auto-mode');
  });

  it('scegliere un\'altra modalità la salva e la deseleziona da Auto', async () => {
    render(<SecurityTab />);
    fireEvent.click(screen.getByText('Safest', { selector: 'span' }));
    expect(localStorage.getItem('homelab_security_mode')).toBe('safest');
    const auto = screen.getByText('Auto', { selector: 'span' }).closest('div[class*="cursor-pointer"]') as HTMLElement;
    expect(auto.className).not.toContain('ring-sky-500');
    await screen.findByTestId('auto-mode');
  });

  it('ha il blocco Modalità Auto con le decisioni del revisore', async () => {
    render(<SecurityTab />);
    const block = await screen.findByTestId('auto-mode');
    expect(within(block).getByRole('heading', { name: 'Modalità Auto' })).toBeTruthy();
    expect(await within(block).findByRole('heading', { name: 'Decisioni del revisore' })).toBeTruthy();
  });
});
