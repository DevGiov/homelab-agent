import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { AutomationRunSummary } from '../../api/automationRuns';
import type { RunActions } from '../../hooks/useRunActions';
import { jsonResponse, mockBackend } from '../../test/backend';
import { useConfirm } from '../../hooks/useConfirm';
import { useRunActions } from '../../hooks/useRunActions';
import { ConfirmDialog } from '../ConfirmDialog';
import { RunsTab } from './RunsTab';

const run = (run_id: string, extra: Partial<AutomationRunSummary> = {}): AutomationRunSummary => ({
  run_id,
  automation_id: 'backup-di-prova',
  version_applied: 1,
  trigger_type: 'manual',
  status: 'completed',
  is_dry_run: false,
  started_at: '2026-11-14T10:00:00Z',
  total_tokens: 0,
  total_duration_ms: 0,
  ...extra,
});

const actions = () =>
  ({
    cancel: vi.fn(),
    pause: vi.fn(),
    resume: vi.fn(),
    remove: vi.fn(),
    toggleFavorite: vi.fn(),
    togglePreserve: vi.fn(),
    removeMany: vi.fn(),
  }) as unknown as RunActions & { remove: ReturnType<typeof vi.fn> };

describe('RunsTab', () => {
  afterEach(cleanup);

  it('caselle e colonne a icona hanno un nome per i lettori di schermo', () => {
    render(<RunsTab runs={[run('run-1'), run('run-2')]} runActions={actions()} onInspect={vi.fn()} onOpenArtifacts={vi.fn()} />);
    expect(screen.getByRole('checkbox', { name: 'Seleziona tutte le esecuzioni visibili' })).toBeTruthy();
    expect(screen.getByRole('checkbox', { name: "Seleziona l'esecuzione run-2" })).toBeTruthy();
    expect(screen.getByRole('columnheader', { name: 'Preferita' })).toBeTruthy();
    expect(screen.getByRole('columnheader', { name: 'Preservata' })).toBeTruthy();
    const unnamed = screen.getAllByRole('columnheader').filter((th) => !th.textContent?.trim() && !th.querySelector('input'));
    expect(unnamed).toEqual([]);
  });

  it("l'eliminazione di un'esecuzione preservata è disattivata, col motivo, e un clic non fa nulla", () => {
    const runActions = actions();
    render(
      <RunsTab runs={[run('run-1'), run('run-3', { is_preserved: true })]} runActions={runActions} onInspect={vi.fn()} onOpenArtifacts={vi.fn()} />,
    );
    const preserved = screen.getByRole('button', { name: "Elimina l'esecuzione run-3" });
    expect(preserved.getAttribute('aria-disabled')).toBe('true');
    expect(preserved.getAttribute('title')).toMatch(/preservata/);
    fireEvent.click(preserved);
    expect(runActions.remove).not.toHaveBeenCalled();

    const normal = screen.getByRole('button', { name: "Elimina l'esecuzione run-1" });
    expect(normal.hasAttribute('aria-disabled')).toBe(false);
    fireEvent.click(normal);
    expect(runActions.remove).toHaveBeenCalledWith('run-1');
  });

  it("il pulsante Annulla c'è solo per le run in corso, in pausa o in attesa di approvazione", () => {
    const runActions = actions();
    render(
      <RunsTab
        runs={[run('r-run', { status: 'running' }), run('r-pau', { status: 'paused' }), run('r-wai', { status: 'waiting_approval' }), run('r-end')]}
        runActions={runActions}
        onInspect={vi.fn()}
        onOpenArtifacts={vi.fn()}
      />,
    );
    for (const id of ['r-run', 'r-pau', 'r-wai']) expect(screen.getByRole('button', { name: `Annulla l'esecuzione ${id}` })).toBeTruthy();
    expect(screen.queryByRole('button', { name: "Annulla l'esecuzione r-end" })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: "Annulla l'esecuzione r-pau" }));
    expect(runActions.cancel).toHaveBeenCalledWith('r-pau');
  });

  it('Annulla chiede conferma col ConfirmDialog e chiama il backend solo se confermata', async () => {
    const { requests } = mockBackend({ 'POST /v1/automations/runs/r-run/cancel': () => jsonResponse({ cancelled: true, run_id: 'r-run', status: 'cancelled' }) });
    const reload = vi.fn();
    const notify = vi.fn();
    const Harness = () => {
      const { confirm, dialog } = useConfirm();
      const [runs, setRuns] = useState([run('r-run', { status: 'running' })]);
      const runActions = useRunActions(notify, reload, setRuns, confirm);
      return (
        <>
          <RunsTab runs={runs} runActions={runActions} onInspect={vi.fn()} onOpenArtifacts={vi.fn()} />
          <ConfirmDialog {...dialog} />
        </>
      );
    };
    render(<Harness />);
    const cancelRequests = () => requests.filter((r) => r.path.endsWith('/cancel'));

    fireEvent.click(screen.getByRole('button', { name: "Annulla l'esecuzione r-run" }));
    const dialog = await screen.findByRole('alertdialog');
    fireEvent.click(screen.getByRole('button', { name: 'Annulla' }));
    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull());
    expect(cancelRequests()).toHaveLength(0);
    expect(dialog).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: "Annulla l'esecuzione r-run" }));
    await screen.findByRole('alertdialog');
    fireEvent.click(screen.getByRole('button', { name: 'Ferma la run' }));
    await waitFor(() => expect(cancelRequests()).toHaveLength(1));
    await waitFor(() => expect(reload).toHaveBeenCalled());
    expect(notify).toHaveBeenCalledWith('success', expect.stringContaining('annullata'));
  });
});
