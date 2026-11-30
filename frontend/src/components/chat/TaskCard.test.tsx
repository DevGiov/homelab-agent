import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { jsonResponse, mockBackend, sseResponse } from '../../test/backend';
import { TaskCard } from './TaskCard';

const ref = { task_id: 'tsk_a', status: 'working' as const, request: 'Riordina le note' };
const detail = (extra: Record<string, unknown> = {}) => ({
  task_id: 'tsk_a',
  thread_id: 't1',
  request: 'Riordina le note',
  mode: 'act',
  status: 'working',
  steps_done: 2,
  current_step: 'Leggo la cartella',
  created_at: '2026-11-30T10:00:00Z',
  events: [
    { id: 1, ts: '2026-11-30T10:00:01Z', type: 'step', data: { phase: 'end', summary: 'Elenco i file', ok: true } },
    { id: 2, ts: '2026-11-30T10:00:02Z', type: 'step', data: { phase: 'end', summary: 'Sposto un file', ok: false } },
  ],
  ...extra,
});

/** Stream non disponibile: 404, quindi la scheda interroga ogni 3 s. */
const noStream = () => jsonResponse({ detail: 'no' }, 404);

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('TaskCard', () => {
  it('mostra stato, passo in corso, passi fatti e il testo breve', async () => {
    mockBackend({ 'GET /v1/tasks/tsk_a': () => jsonResponse(detail()), 'GET /v1/tasks/tsk_a/stream': noStream });
    render(<TaskCard taskRef={ref} text="Ci penso io." />);
    expect(screen.getByText('Ci penso io.')).toBeTruthy();
    expect(screen.getByText('In corso')).toBeTruthy();
    await screen.findByText('In corso: Leggo la cartella');
    expect(screen.getByText('2 passi fatti')).toBeTruthy();
  });

  it('il dettaglio dei passi si apre e si chiude', async () => {
    mockBackend({ 'GET /v1/tasks/tsk_a': () => jsonResponse(detail()), 'GET /v1/tasks/tsk_a/stream': noStream });
    render(<TaskCard taskRef={ref} />);
    const toggle = await screen.findByRole('button', { name: 'Mostra i passi' });
    expect(screen.queryByText('Elenco i file')).toBeNull();
    fireEvent.click(toggle);
    expect(screen.getByText('Elenco i file')).toBeTruthy();
    expect(screen.getByLabelText('Non riuscito')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Nascondi i passi' }));
    expect(screen.queryByText('Elenco i file')).toBeNull();
  });

  it('Pausa aggiorna lo stato e offre Riprendi', async () => {
    const { requests } = mockBackend({
      'GET /v1/tasks/tsk_a': () => jsonResponse(detail()),
      'GET /v1/tasks/tsk_a/stream': noStream,
      'POST /v1/tasks/tsk_a/pause': () => jsonResponse(detail({ status: 'paused' })),
      'POST /v1/tasks/tsk_a/resume': () => jsonResponse(detail({ status: 'working' })),
    });
    render(<TaskCard taskRef={ref} />);
    fireEvent.click(await screen.findByRole('button', { name: /Pausa/ }));
    await screen.findByText('In pausa');
    fireEvent.click(screen.getByRole('button', { name: /Riprendi/ }));
    await waitFor(() => expect(screen.getByText('In corso')).toBeTruthy());
    expect(requests.filter((r) => r.method === 'POST').map((r) => r.path)).toEqual(['/v1/tasks/tsk_a/pause', '/v1/tasks/tsk_a/resume']);
  });

  it('Annulla chiede conferma nel dialogo dell\'app e non invia se si rinuncia', async () => {
    const { requests } = mockBackend({
      'GET /v1/tasks/tsk_a': () => jsonResponse(detail()),
      'GET /v1/tasks/tsk_a/stream': noStream,
      'POST /v1/tasks/tsk_a/cancel': () => jsonResponse(detail({ status: 'canceled' })),
    });
    render(<TaskCard taskRef={ref} />);
    fireEvent.click(await screen.findByRole('button', { name: /Annulla/ }));
    const dialog = await screen.findByRole('alertdialog');
    expect(dialog.textContent).toContain('Annullare il task?');
    fireEvent.click(screen.getAllByRole('button', { name: 'Annulla' }).find((b) => dialog.contains(b))!);
    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull());
    expect(requests.some((r) => r.method === 'POST')).toBe(false);

    fireEvent.click(screen.getByRole('button', { name: /Annulla/ }));
    fireEvent.click(await screen.findByRole('button', { name: 'Annulla il task' }));
    await screen.findByText('Annullato');
    expect(requests.filter((r) => r.method === 'POST')).toHaveLength(1);
    expect(screen.queryByRole('button', { name: /Pausa/ })).toBeNull();
  });

  it('un 409 al comando compare come errore leggibile', async () => {
    mockBackend({
      'GET /v1/tasks/tsk_a': () => jsonResponse(detail()),
      'GET /v1/tasks/tsk_a/stream': noStream,
      'POST /v1/tasks/tsk_a/pause': () => jsonResponse({ detail: { code: 'task_finished' } }, 409),
    });
    render(<TaskCard taskRef={ref} />);
    fireEvent.click(await screen.findByRole('button', { name: /Pausa/ }));
    expect((await screen.findByRole('alert')).textContent).toBe('Il task è già finito.');
  });

  it('segue lo stream: un passo aggiorna la scheda, `final` rilegge e avvisa una volta', async () => {
    let reads = 0;
    mockBackend({
      'GET /v1/tasks/tsk_a': () => jsonResponse(reads++ < 1 ? detail() : detail({ status: 'completed', current_step: null, steps_done: 3 })),
      'GET /v1/tasks/tsk_a/stream': () =>
        sseResponse([{ type: 'step', phase: 'start', summary: 'Scrivo il riepilogo' }, { type: 'final' }, '[DONE]']),
    });
    const onFinished = vi.fn();
    render(<TaskCard taskRef={ref} onFinished={onFinished} />);
    await screen.findByText('Fatto');
    expect(onFinished).toHaveBeenCalledTimes(1);
    expect(onFinished.mock.calls[0][0]).toMatchObject({ task_id: 'tsk_a', status: 'completed' });
    expect(screen.getByText('3 passi fatti')).toBeTruthy();
  });

  it('un task già finito alla comparsa non avvisa (la cronologia riletta non deve ripartire)', async () => {
    const fetchSpy = mockBackend({ 'GET /v1/tasks/tsk_a': () => jsonResponse(detail({ status: 'completed' })) });
    const onFinished = vi.fn();
    render(<TaskCard taskRef={{ ...ref, status: 'completed' }} onFinished={onFinished} />);
    await screen.findByText('Fatto');
    expect(onFinished).not.toHaveBeenCalled();
    expect(fetchSpy.requests.some((r) => r.path.endsWith('/stream'))).toBe(false);
  });

  describe('senza stream', () => {
    beforeEach(() => vi.useFakeTimers({ shouldAdvanceTime: true }));

    it('interroga ogni 3 s e avvisa alla fine', async () => {
      let reads = 0;
      const { requests } = mockBackend({
        'GET /v1/tasks/tsk_a': () => jsonResponse(++reads < 3 ? detail() : detail({ status: 'failed', status_reason: 'disco pieno' })),
        'GET /v1/tasks/tsk_a/stream': noStream,
      });
      const onFinished = vi.fn();
      render(<TaskCard taskRef={ref} onFinished={onFinished} />);
      await waitFor(() => expect(reads).toBe(1));
      await act(() => vi.advanceTimersByTimeAsync(2900));
      expect(reads).toBe(1);
      await act(() => vi.advanceTimersByTimeAsync(200));
      expect(reads).toBe(2);
      await act(() => vi.advanceTimersByTimeAsync(3000));
      await screen.findByText('Non riuscito');
      expect(onFinished).toHaveBeenCalledTimes(1);
      const after = requests.length;
      await act(() => vi.advanceTimersByTimeAsync(9000));
      expect(requests.length).toBe(after);
    });
  });
});
