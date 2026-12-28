import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { jsonResponse, mockBackend } from '../test/backend';
import { ApprovalsPanel } from './ApprovalsPanel';

afterEach(cleanup);

const pending = { request_id: 'apr_7', tool_name: 'restart_demo', arguments: {}, thread_id: 't1', mode: 'act', age_seconds: 5 };

describe('ApprovalsPanel', () => {
  it('la risposta della risoluzione, con resumed e thread_id, arriva a onResolved', async () => {
    const resolution = { request_id: 'apr_7', status: 'approved', resumed: true, thread_id: 't1' };
    const { requests } = mockBackend({
      'GET /v1/approvals': () => jsonResponse({ pending: [pending] }),
      'POST /v1/approvals/apr_7/resolve': () => jsonResponse(resolution),
    });
    const onResolved = vi.fn();
    render(<ApprovalsPanel threadId="t1" onResolved={onResolved} />);

    fireEvent.click(await screen.findByRole('button', { name: /Sì/ }));

    await waitFor(() => expect(onResolved).toHaveBeenCalledWith('apr_7', 'approve', resolution));
    expect(requests.find((r) => r.path === '/v1/approvals/apr_7/resolve')?.body).toMatchObject({ action: 'approve' });
  });

  it('un rifiuto porta l\'azione deny', async () => {
    mockBackend({
      'GET /v1/approvals': () => jsonResponse({ pending: [pending] }),
      'POST /v1/approvals/apr_7/resolve': () => jsonResponse({ request_id: 'apr_7', status: 'denied' }),
    });
    const onResolved = vi.fn();
    render(<ApprovalsPanel threadId="t1" onResolved={onResolved} />);
    fireEvent.click(await screen.findByRole('button', { name: /No/ }));
    await waitFor(() => expect(onResolved).toHaveBeenCalledWith('apr_7', 'deny', expect.objectContaining({ status: 'denied' })));
  });

  it('il titolo è la domanda in parole semplici, se il server la manda', async () => {
    mockBackend({ 'GET /v1/approvals': () => jsonResponse({ pending: [{ ...pending, question: 'Riavvio il contenitore demo?' }] }) });
    render(<ApprovalsPanel threadId="t1" />);
    expect(await screen.findByText('Riavvio il contenitore demo?')).toBeTruthy();
    expect(screen.queryByText('restart_demo')).toBeNull();
  });

  it('mostra il parere del revisore della richiesta in attesa', async () => {
    mockBackend({
      'GET /v1/approvals': () =>
        jsonResponse({ pending: [{ ...pending, auto_review: { decision: 'deny', reason: 'Fuori dal compito richiesto.', phase: 'shadow', class: 'infra_change', rule: null, model: 'demo' } }] }),
    });
    render(<ApprovalsPanel threadId="t1" />);
    expect((await screen.findByTestId('auto-review')).textContent).toContain('Il revisore avrebbe: rifiutato — Fuori dal compito richiesto.');
  });
});
