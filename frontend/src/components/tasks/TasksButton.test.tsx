import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { jsonResponse, mockBackend } from '../../test/backend';
import { TasksButton } from './TasksButton';

const task = (id: string, status: string, extra: Record<string, unknown> = {}) => ({
  task_id: id,
  thread_id: `th_${id}`,
  request: `Richiesta ${id}`,
  mode: 'act',
  status,
  steps_done: 0,
  current_step: null,
  created_at: '2026-11-30T10:00:00Z',
  ...extra,
});

const listCalls = (requests: { path: string; search: string }[], status: string) =>
  requests.filter((r) => r.path === '/v1/tasks' && r.search.includes(`status=${status}`)).length;

beforeEach(() => vi.useFakeTimers({ shouldAdvanceTime: true }));
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  window.history.replaceState(null, '', '/');
});

describe('TasksButton', () => {
  it('mostra il conteggio dei task attivi e lo aggiorna ogni 5 s, poi smette a zero', async () => {
    let active = [task('a', 'working'), task('b', 'submitted')];
    const { requests } = mockBackend({ 'GET /v1/tasks': () => jsonResponse(active) });
    render(<TasksButton />);
    expect((await screen.findByTestId('tasks-count')).textContent).toBe('2');
    expect(screen.getByRole('button', { name: 'Attività: 2 task attivi' })).toBeTruthy();

    active = [task('a', 'working')];
    await act(() => vi.advanceTimersByTimeAsync(5100));
    await waitFor(() => expect(screen.getByTestId('tasks-count').textContent).toBe('1'));

    active = [];
    await act(() => vi.advanceTimersByTimeAsync(5100));
    await waitFor(() => expect(screen.queryByTestId('tasks-count')).toBeNull());
    const calls = listCalls(requests, 'active');
    await act(() => vi.advanceTimersByTimeAsync(20000));
    expect(listCalls(requests, 'active')).toBe(calls);
  });

  it('rilegge quando la finestra torna in primo piano', async () => {
    const { requests } = mockBackend({ 'GET /v1/tasks': () => jsonResponse([]) });
    render(<TasksButton />);
    await waitFor(() => expect(listCalls(requests, 'active')).toBe(1));
    act(() => {
      window.dispatchEvent(new Event('focus'));
    });
    await waitFor(() => expect(listCalls(requests, 'active')).toBe(2));
  });

  it('un backend che risponde con un errore lascia il pulsante senza conteggio', async () => {
    mockBackend({});
    render(<TasksButton />);
    expect(await screen.findByRole('button', { name: 'Attività' })).toBeTruthy();
    expect(screen.queryByTestId('tasks-count')).toBeNull();
  });

  it('il pannello elenca attivi e recenti, con link alla conversazione e comandi', async () => {
    const { requests } = mockBackend({
      'GET /v1/tasks': (req) =>
        jsonResponse(req.search.includes('status=all') ? [task('a', 'working'), task('z', 'completed')] : [task('a', 'working')]),
      'POST /v1/tasks/a/pause': () => jsonResponse(task('a', 'paused')),
    });
    render(<TasksButton />);
    fireEvent.click(await screen.findByRole('button', { name: /^Attività/ }));
    const dialog = await screen.findByRole('dialog', { name: 'Attività' });
    await screen.findByText('Richiesta z');
    expect(screen.getByText('Finite di recente')).toBeTruthy();
    expect(screen.getByText('Fatto')).toBeTruthy();

    // La richiesta apre la pagina del task; la conversazione è un link a parte
    const link = screen.getByRole('link', { name: 'Richiesta a' });
    expect(link.getAttribute('href')).toBe('/attivita/a');
    expect(screen.getAllByRole('link', { name: 'Apri la conversazione' })[0].getAttribute('href')).toBe('/c/th_a');
    fireEvent.click(screen.getByRole('button', { name: /Pausa/ }));
    await waitFor(() => expect(requests.some((r) => r.path === '/v1/tasks/a/pause')).toBe(true));

    fireEvent.click(link);
    expect(window.location.pathname).toBe('/attivita/a');
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(dialog.isConnected).toBe(false);
  });
});
