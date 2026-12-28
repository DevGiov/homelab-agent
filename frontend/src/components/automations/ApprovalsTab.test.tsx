import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { AutomationApprovalItem } from '../../api/automationRuns';
import { jsonResponse, mockBackend } from '../../test/backend';
import { ApprovalsTab } from './ApprovalsTab';

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

/** Una richiesta nata in chat: `run_id` è l'id della conversazione e non c'è uno step. */
const chatRequest = (request_id: string, run_id = 'thr-1'): AutomationApprovalItem => ({
  request_id,
  run_id,
  tool_name: 'media__download_film',
  arguments: { title: 'Uno' },
  question: 'Scarico «Uno»?',
  status: 'pending',
  created_at: '2026-11-14T10:00:00Z',
});

const runRequest: AutomationApprovalItem = {
  request_id: 'apr_run',
  run_id: 'run-1',
  step_run_id: 'step-1',
  tool_name: 'restart_demo',
  arguments: {},
  status: 'pending',
  created_at: '2026-11-14T10:00:00Z',
};

const resolution = (request_id: string) => ({ request_id, status: 'approved', resumed: true, thread_id: 'thr-1' });

const props = () => ({ notify: vi.fn(), reload: vi.fn(), onOpenConversation: vi.fn(), onApprovalResolved: vi.fn() });

describe('ApprovalsTab, richieste nate in chat', () => {
  it('mostra la domanda e porta alla conversazione; una richiesta di una run no', () => {
    const p = props();
    render(<ApprovalsTab approvals={[chatRequest('apr_1'), runRequest]} {...p} />);
    expect(screen.getByRole('heading', { name: 'Scarico «Uno»?' })).toBeTruthy();
    const open = screen.getAllByRole('button', { name: 'Apri la chat' });
    expect(open).toHaveLength(1);
    fireEvent.click(open[0]);
    expect(p.onOpenConversation).toHaveBeenCalledWith('thr-1');
  });

  it('decisa da qui: una sola chiamata, la chat lo viene a sapere e l\'elenco si rilegge', async () => {
    let answer!: (res: Response) => void;
    const { requests } = mockBackend({
      'POST /v1/automations/runs/thr-1/approvals/apr_1/resolve': () => new Promise<Response>((resolve) => (answer = resolve)),
    });
    const p = props();
    render(<ApprovalsTab approvals={[chatRequest('apr_1')]} {...p} />);
    const approve = screen.getByRole('button', { name: 'Approva ed Esegui' });
    fireEvent.click(approve);
    fireEvent.click(approve);
    fireEvent.click(screen.getByRole('button', { name: 'Nega' }));
    await waitFor(() => expect(requests).toHaveLength(1));
    await act(async () => answer(jsonResponse(resolution('apr_1'))));

    expect(p.onApprovalResolved).toHaveBeenCalledWith('apr_1', 'approve', resolution('apr_1'));
    expect(p.notify).toHaveBeenCalledWith('success', 'Richiesta approvata: il seguito arriva nella chat.');
    expect(p.reload).toHaveBeenCalledTimes(1);
  });

  it('una richiesta di una run non tocca la chat', async () => {
    mockBackend({ 'POST /v1/automations/runs/run-1/approvals/apr_run/resolve': () => jsonResponse({ status: 'ok' }) });
    const p = props();
    render(<ApprovalsTab approvals={[runRequest]} {...p} />);
    fireEvent.click(screen.getByRole('button', { name: 'Approva ed Esegui' }));
    await waitFor(() => expect(p.notify).toHaveBeenCalledWith('success', 'Richiesta approvata ed eseguita con successo.'));
    expect(p.onApprovalResolved).not.toHaveBeenCalled();
  });

  it('già decisa altrove: l\'errore si vede e l\'elenco si rilegge', async () => {
    mockBackend({
      'POST /v1/automations/runs/thr-1/approvals/apr_1/resolve': () =>
        jsonResponse({ detail: { code: 'already_resolved', action: 'denied', message: 'Già decisa.' } }, 409),
    });
    const p = props();
    render(<ApprovalsTab approvals={[chatRequest('apr_1')]} {...p} />);
    fireEvent.click(screen.getByRole('button', { name: 'Nega' }));
    await waitFor(() => expect(p.reload).toHaveBeenCalledTimes(1));
    expect(p.notify.mock.calls[0][0]).toBe('error');
    expect(p.onApprovalResolved).not.toHaveBeenCalled();
  });
});
