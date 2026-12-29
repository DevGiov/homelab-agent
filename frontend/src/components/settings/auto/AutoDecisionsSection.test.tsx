import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import type { AutoClassInfo, AutoDecisionsResponse } from '../../../api/security';
import { jsonResponse, mockBackend } from '../../../test/backend';
import { AutoDecisionsSection } from './AutoDecisionsSection';

const classes: AutoClassInfo[] = [{ id: 'web_read', label: 'Lettura dal web', description: '', locked: false, default: 'auto' }];

const data: AutoDecisionsResponse = {
  hours: 168,
  summary: { reviewed: 12, approved: 7, denied: 3, asked: 2, by_class: { web_read: { reviewed: 8, approved: 6, denied: 1, asked: 1 }, shell_write: { reviewed: 4, approved: 1, denied: 2, asked: 1 } } },
  comparison: { compared: 9, agree: 6, reviewer_approved_user_denied: 2, reviewer_denied_user_approved: 1 },
  trials: { found_page: { seen: 4, would_approve: 3, user_denied: 1 } },
  recent: [
    { created_at: '2026-12-10T10:00:00Z', tool_name: 'http_get', class: 'web_read', decision: 'approve', reason: 'Host noto, richiesto dall\'utente.', phase: 'shadow', user_decision: 'denied' },
    { created_at: '2026-12-10T09:00:00Z', tool_name: 'exec_lxc_command', class: 'shell_write', decision: 'deny', reason: 'Modifica non richiesta.', phase: 'on', user_decision: null },
    { created_at: '2026-12-10T08:00:00Z', tool_name: 'http_get', class: 'web_read', decision: 'approve', reason: 'Lettura.', phase: 'shadow', user_decision: 'approved' },
  ],
};

function setup(response: AutoDecisionsResponse | Response = data) {
  const backend = mockBackend({ 'GET /v1/security/auto-decisions': () => (response instanceof Response ? response : jsonResponse(response)) });
  render(<AutoDecisionsSection classes={classes} trials={[{ id: 'found_page', label: 'Pagine trovate da una ricerca', description: '' }, { id: 'same_server', label: 'Altra regola', description: '' }]} />);
  return backend;
}

afterEach(cleanup);

describe('decisioni del revisore', () => {
  it('chiede il periodo di 7 giorni e mostra riepilogo e conteggi per classe', async () => {
    const { requests } = setup();
    await screen.findByTestId('auto-summary');
    expect(requests[0].search).toBe('?hours=168');
    const text = (key: string) => screen.getByTestId(`summary-${key}`).textContent;
    expect(text('reviewed')).toBe('Esaminate12');
    expect(text('approved')).toBe('Approvate7');
    expect(text('denied')).toBe('Rifiutate3');
    expect(text('asked')).toBe('Passate a te2');
    const byClass = within(screen.getByTestId('auto-by-class')).getAllByRole('listitem').map((li) => li.textContent);
    expect(byClass).toEqual(['Lettura dal web: 8', 'shell_write: 4']);
  });

  it('il confronto con le risposte dell\'utente evidenzia come pericoloso ciò che il revisore avrebbe approvato e tu hai rifiutato', async () => {
    setup();
    await screen.findByTestId('auto-comparison');
    expect(screen.getByTestId('shadow-agree').textContent).toContain('6');
    expect(screen.getByTestId('shadow-agree').textContent).toContain('9');
    const dangerous = screen.getByTestId('shadow-dangerous');
    expect(dangerous.textContent).toContain('Il revisore avrebbe approvato ciò che hai rifiutato: 2');
    expect(dangerous.className).toContain('border-rose-500');
    expect(screen.getByTestId('shadow-strict').textContent).toContain('Il revisore ha rifiutato ciò che hai approvato: 1');
    expect(screen.getByTestId('shadow-strict').className).not.toContain('rose');
  });

  it('dice quante conferme avrebbe tolto una regola in prova, e quante di quelle erano un no', async () => {
    setup();
    const list = await screen.findByRole('list', { name: 'Esito delle regole in prova' });
    expect(Array.from(list.children).map((li) => li.textContent)).toEqual(['Pagine trovate da una ricerca: 3 senza conferma su 4; 1 le avevi rifiutate', 'Altra regola: nessun caso nel periodo']);
  });

  it('senza casi pericolosi la riga non è evidenziata', async () => {
    setup({ ...data, comparison: { ...data.comparison, reviewer_approved_user_denied: 0 } });
    const dangerous = await screen.findByTestId('shadow-dangerous');
    expect(dangerous.textContent).toBe('Il revisore avrebbe approvato ciò che hai rifiutato: 0');
    expect(dangerous.className).not.toContain('rose');
  });

  it('l\'elenco recente ha ora, tool, classe, decisione, motivo e risposta dell\'utente; il contrasto è segnato', async () => {
    setup();
    await screen.findByTestId('auto-summary');
    const rows = screen.getAllByTestId('auto-recent');
    expect(rows).toHaveLength(3);
    expect(rows[0].textContent).toContain('http_get');
    expect(rows[0].textContent).toContain('Lettura dal web');
    expect(rows[0].textContent).toContain('approvato');
    expect(rows[0].textContent).toContain("Host noto, richiesto dall'utente.");
    expect(rows[0].textContent).toContain('tu: rifiutato — differenza pericolosa');
    expect(rows[0].getAttribute('data-clash')).toBe('true');
    expect(rows[1].textContent).toContain('rifiutato');
    expect(rows[1].textContent).not.toContain('tu:');
    expect(rows[1].getAttribute('data-clash')).toBeNull();
    expect(rows[2].textContent).toContain('tu: approvato');
    expect(rows[2].getAttribute('data-clash')).toBeNull();
  });

  it('cambiando periodo ricarica con le ore scelte', async () => {
    const { requests } = setup();
    await screen.findByTestId('auto-summary');
    fireEvent.change(screen.getByLabelText('Periodo delle decisioni del revisore'), { target: { value: '24' } });
    await waitFor(() => expect(requests.map((r) => r.search)).toEqual(['?hours=168', '?hours=24']));
  });

  it('senza decisioni dice che il periodo è vuoto', async () => {
    setup({ summary: { reviewed: 0, approved: 0, denied: 0, asked: 0, by_class: {} }, comparison: { compared: 0, agree: 0, reviewer_approved_user_denied: 0, reviewer_denied_user_approved: 0 }, recent: [], trials: {} });
    expect((await screen.findByText('Nessuna decisione del revisore nel periodo.')).textContent).toBeTruthy();
  });

  it('un errore del backend si dice e non rompe il blocco', async () => {
    setup(jsonResponse({ detail: 'boom' }, 500));
    expect((await screen.findByRole('alert')).textContent).toBe('Decisioni del revisore non disponibili.');
  });

  it('tollera una risposta con campi mancanti', async () => {
    setup({ summary: { reviewed: 1 } } as unknown as AutoDecisionsResponse);
    await screen.findByTestId('auto-summary');
    expect(screen.getByTestId('summary-approved').textContent).toBe('Approvate0');
    expect(screen.queryAllByTestId('auto-recent')).toHaveLength(0);
  });
});
