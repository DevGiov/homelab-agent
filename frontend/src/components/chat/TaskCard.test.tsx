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

  it.each(['failed', 'canceled', 'completed'])('un task %s non mostra "In corso", anche se il backend manda ancora il passo', async (status) => {
    mockBackend({ 'GET /v1/tasks/tsk_a': () => jsonResponse(detail({ status, current_step: 'proxmox-mcp__exec_lxc_command(…)' })), 'GET /v1/tasks/tsk_a/stream': noStream });
    render(<TaskCard taskRef={{ ...ref, status: status as 'failed' }} />);
    await screen.findByText('2 passi fatti');
    await waitFor(() => expect(screen.queryByText(/In corso:/)).toBeNull());
  });

  it('"Dettagli" porta alla pagina del task', async () => {
    mockBackend({ 'GET /v1/tasks/tsk_a': () => jsonResponse(detail()), 'GET /v1/tasks/tsk_a/stream': noStream });
    render(<TaskCard taskRef={ref} />);
    const link = await screen.findByRole('link', { name: 'Dettagli' });
    expect(link.getAttribute('href')).toBe('/attivita/tsk_a');
    fireEvent.click(link);
    expect(window.location.pathname).toBe('/attivita/tsk_a');
    window.history.replaceState(null, '', '/');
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

  it.each(['submitted', 'input_required', 'paused'])('un task %s non offre "Pausa": il backend risponde 409 not_working (T-3)', async (status) => {
    mockBackend({ 'GET /v1/tasks/tsk_a': () => jsonResponse(detail({ status })), 'GET /v1/tasks/tsk_a/stream': noStream });
    render(<TaskCard taskRef={{ ...ref, status: status as 'working' }} />);
    expect(await screen.findByRole('button', { name: /Annulla/ })).toBeTruthy();
    expect(screen.queryByRole('button', { name: /Pausa/ })).toBeNull();
  });

  it('il 409 not_working ha il suo testo', async () => {
    mockBackend({
      'GET /v1/tasks/tsk_a': () => jsonResponse(detail()),
      'GET /v1/tasks/tsk_a/stream': noStream,
      'POST /v1/tasks/tsk_a/pause': () => jsonResponse({ detail: { code: 'not_working' } }, 409),
    });
    render(<TaskCard taskRef={ref} />);
    fireEvent.click(await screen.findByRole('button', { name: /Pausa/ }));
    expect((await screen.findByRole('alert')).textContent).toBe('Il task non sta lavorando: la pausa vale solo mentre lavora.');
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

  it('l\'elenco dei passi segue lo stream, e lo stesso indice non conta due volte (T-7)', async () => {
    mockBackend({
      'GET /v1/tasks/tsk_a': () => jsonResponse(detail()),
      'GET /v1/tasks/tsk_a/stream': () =>
        sseResponse([
          { type: 'step', phase: 'start', index: 3, tool: 'write_file', summary: 'Scrivo il riepilogo' },
          { type: 'step', phase: 'end', index: 3, tool: 'write_file', summary: 'Scrivo il riepilogo', ok: true },
          { type: 'step', phase: 'end', index: 3, tool: 'write_file', summary: 'Scrivo il riepilogo', ok: true },
          '[DONE]',
        ]),
    });
    render(<TaskCard taskRef={ref} />);
    await screen.findByText('3 passi fatti');
    fireEvent.click(await screen.findByRole('button', { name: 'Mostra i passi' }));
    expect(screen.getAllByRole('listitem').map((li) => li.textContent)).toEqual(['Elenco i file', 'Sposto un file', 'Scrivo il riepilogo']);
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

  describe('nota', () => {
    const noteBackend = (extra: Record<string, () => Response> = {}, status = 'working') => {
      let notes = 0;
      return mockBackend({
        'GET /v1/tasks/tsk_a': () =>
          jsonResponse(
            detail({
              status,
              events: [
                { id: 1, ts: 't', type: 'step', data: { phase: 'end', summary: 'Elenco i file', ok: true } },
                ...(notes ? [{ id: 2, ts: 't', type: 'note', data: { text: 'Usa la cartella nuova', source: 'web' } }] : []),
                { id: 3, ts: 't', type: 'step', data: { phase: 'end', summary: 'Sposto un file', ok: true } },
              ],
            })
          ),
        'GET /v1/tasks/tsk_a/stream': noStream,
        'POST /v1/tasks/tsk_a/notes': () => {
          notes += 1;
          return jsonResponse(detail({ status }));
        },
        ...extra,
      });
    };

    it.each(['submitted', 'working', 'paused', 'input_required'])('il campo è attivo con il task %s', async (status) => {
      noteBackend({}, status);
      render(<TaskCard taskRef={{ ...ref, status: status as 'working' }} />);
      await screen.findByLabelText('Aggiungi una nota');
      expect((screen.getByLabelText('Aggiungi una nota') as HTMLInputElement).disabled).toBe(false);
      expect(screen.getByRole('button', { name: /Invia nota/ })).toBeTruthy();
    });

    it.each(['completed', 'failed', 'canceled'])('non c\'è quando il task è %s: il backend risponderebbe 409 e la nota non farebbe nulla', async (status) => {
      noteBackend({}, status);
      render(<TaskCard taskRef={{ ...ref, status: status as 'completed' }} />);
      await screen.findByText(status === 'completed' ? 'Fatto' : status === 'failed' ? 'Non riuscito' : 'Annullato');
      expect(screen.queryByLabelText('Aggiungi una nota')).toBeNull();
      expect(screen.queryByRole('button', { name: /Invia nota/ })).toBeNull();
    });

    it('il pulsante resta spento con il campo vuoto o di soli spazi', async () => {
      noteBackend();
      render(<TaskCard taskRef={ref} />);
      const button = (await screen.findByRole('button', { name: /Invia nota/ })) as HTMLButtonElement;
      expect(button.disabled).toBe(true);
      fireEvent.change(screen.getByLabelText('Aggiungi una nota'), { target: { value: '   ' } });
      expect(button.disabled).toBe(true);
    });

    it('una nota che l\'esecutore non riceve lo dice con il motivo, al posto di "Nota aggiunta." (T-4)', async () => {
      const notice = "Nota salvata, ma l'esecutore non la riceve: Dati private (messaggio) verso executor:claude, che ammette al massimo internal. La troverai in fondo al risultato.";
      noteBackend({ 'POST /v1/tasks/tsk_a/notes': () => jsonResponse({ ...detail(), note_notice: notice }) });
      render(<TaskCard taskRef={ref} />);
      fireEvent.change(await screen.findByLabelText('Aggiungi una nota'), { target: { value: 'Una nota privata' } });
      fireEvent.click(screen.getByRole('button', { name: /Invia nota/ }));
      await screen.findByText(notice);
      expect(screen.queryByText('Nota aggiunta.')).toBeNull();
    });

    it('invio: manda il testo senza spazi, svuota il campo, dice "Nota aggiunta." e rilegge il dettaglio', async () => {
      const { requests } = noteBackend();
      render(<TaskCard taskRef={ref} />);
      fireEvent.click(await screen.findByRole('button', { name: 'Mostra i passi' }));
      const input = screen.getByLabelText('Aggiungi una nota') as HTMLInputElement;
      fireEvent.change(input, { target: { value: '  Usa la cartella nuova  ' } });
      fireEvent.click(screen.getByRole('button', { name: /Invia nota/ }));
      await screen.findByText('Nota aggiunta.');
      expect(input.value).toBe('');
      expect(requests.find((r) => r.method === 'POST')?.body).toEqual({ text: 'Usa la cartella nuova' });
      // La rilettura porta l'evento: la nota compare tra i passi, nell'ordine
      await screen.findByText('Nota: Usa la cartella nuova');
      const items = screen.getAllByRole('listitem').map((li) => li.textContent);
      expect(items).toEqual(['Elenco i file', 'Nota: Usa la cartella nuova', 'Sposto un file']);
    });

    it('durante l\'invio il pulsante è spento', async () => {
      let release: (r: Response) => void = () => {};
      noteBackend({ 'POST /v1/tasks/tsk_a/notes': () => new Promise<Response>((r) => (release = r)) as never });
      render(<TaskCard taskRef={ref} />);
      fireEvent.change(await screen.findByLabelText('Aggiungi una nota'), { target: { value: 'ciao' } });
      const button = screen.getByRole('button', { name: /Invia nota/ }) as HTMLButtonElement;
      fireEvent.click(button);
      await waitFor(() => expect(button.disabled).toBe(true));
      await act(async () => release(jsonResponse(detail())));
    });

    it('il 409 task_finished mostra il messaggio come avviso e tiene il testo', async () => {
      noteBackend({ 'POST /v1/tasks/tsk_a/notes': () => jsonResponse({ detail: { code: 'task_finished' } }, 409) });
      render(<TaskCard taskRef={ref} />);
      const input = (await screen.findByLabelText('Aggiungi una nota')) as HTMLInputElement;
      fireEvent.change(input, { target: { value: 'tardi' } });
      fireEvent.click(screen.getByRole('button', { name: /Invia nota/ }));
      const alert = await screen.findByRole('alert');
      expect(alert.textContent).toBe('Il task è già finito: scrivi un messaggio nuovo.');
      expect(input.value).toBe('tardi');
      expect(screen.queryByText('Nota aggiunta.')).toBeNull();
    });
  });

  describe('annullamento delle modifiche', () => {
    const done = (extra: Record<string, unknown> = {}) =>
      detail({ status: 'completed', current_step: null, effects: { total: 3, reversible: 2 }, ...extra });
    const doneRef = { ...ref, status: 'completed' as const };
    const revertButton = () => screen.queryByRole('button', { name: 'Annulla quello che ha fatto' });

    it('il pulsante c\'è solo per un task finito con effetti reversibili e senza reverted_at', async () => {
      const cases: [string, Record<string, unknown>, boolean][] = [
        ['completed', {}, true],
        ['failed', { status: 'failed' }, true],
        ['canceled', { status: 'canceled' }, true],
        ['working', { status: 'working' }, false],
        ['zero reversibili', { effects: { total: 2, reversible: 0 } }, false],
        ['già annullato', { reverted_at: '2026-11-30T12:00:00Z' }, false],
      ];
      for (const [name, extra, visible] of cases) {
        mockBackend({ 'GET /v1/tasks/tsk_a': () => jsonResponse(done(extra)), 'GET /v1/tasks/tsk_a/stream': noStream });
        render(<TaskCard taskRef={doneRef} />);
        await screen.findByText('Mostra i passi', {}, { timeout: 100 }).catch(() => null);
        await waitFor(() => expect(screen.getByTestId('task-card').textContent).toContain('passi fatti'));
        await act(async () => {});
        expect(!!revertButton(), name).toBe(visible);
        cleanup();
      }
    });

    it('mostra la data dell\'annullamento', async () => {
      mockBackend({ 'GET /v1/tasks/tsk_a': () => jsonResponse(done({ reverted_at: '2026-11-30T12:00:00Z', revert_done: true })), 'GET /v1/tasks/tsk_a/stream': noStream });
      render(<TaskCard taskRef={doneRef} />);
      await screen.findByText(/^Annullate il /);
    });

    it('la conferma elenca le modifiche ancora annullabili', async () => {
      const events = [
        { id: 1, ts: 't', type: 'effect', data: { tool: 'calendar_create_event', summary: 'crea Cena', reversible: true } },
        { id: 2, ts: 't', type: 'effect', data: { tool: 'calendar_delete_event', summary: 'cancella Aperitivo', reversible: true } },
        { id: 3, ts: 't', type: 'effect', data: { tool: 'frob', summary: 'frob', reversible: false } },
      ];
      mockBackend({
        'GET /v1/tasks/tsk_a': () => jsonResponse(done({ events })),
        'GET /v1/tasks/tsk_a/stream': noStream,
      });
      render(<TaskCard taskRef={doneRef} />);
      fireEvent.click(await screen.findByRole('button', { name: 'Annulla quello che ha fatto' }));
      const dialog = await screen.findByRole('alertdialog');
      expect(dialog.textContent).toContain('- crea Cena');
      expect(dialog.textContent).toContain('- cancella Aperitivo');
      expect(dialog.textContent).not.toContain('- frob');
    });

    it('mentre il ritorno indietro gira lo dice', async () => {
      mockBackend({
        'GET /v1/tasks/tsk_a': () => jsonResponse(done({ reverted_at: '2026-11-30T12:00:00Z', revert_done: false })),
        'GET /v1/tasks/tsk_a/stream': noStream,
      });
      render(<TaskCard taskRef={doneRef} />);
      await screen.findByText('Annullamento delle modifiche in corso…');
    });

    it('chiede conferma con N e chiama solo se confermata', async () => {
      const { requests } = mockBackend({
        'GET /v1/tasks/tsk_a': () => jsonResponse(done()),
        'GET /v1/tasks/tsk_a/stream': noStream,
        'POST /v1/tasks/tsk_a/revert': () => jsonResponse(done(), 202),
      });
      render(<TaskCard taskRef={doneRef} />);
      fireEvent.click(await screen.findByRole('button', { name: 'Annulla quello che ha fatto' }));
      const dialog = await screen.findByRole('alertdialog');
      expect(dialog.textContent).toContain("Annullo le 2 modifiche del task? Quelle senza un'inversa restano: te le elenco.");
      fireEvent.click(screen.getAllByRole('button', { name: 'Annulla' }).find((b) => dialog.contains(b))!);
      await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull());
      expect(requests.filter((r) => r.method === 'POST')).toHaveLength(0);
      fireEvent.click(screen.getByRole('button', { name: 'Annulla quello che ha fatto' }));
      fireEvent.click(await screen.findByRole('button', { name: 'Annulla le modifiche' }));
      await waitFor(() => expect(requests.filter((r) => r.method === 'POST').map((r) => r.path)).toEqual(['/v1/tasks/tsk_a/revert']));
    });

    it('segue il task ogni 3 s finché l\'annullamento è completo, poi chiama onFinished', async () => {
      let reads = 0;
      const revertEvents = [
        { id: 5, ts: 't', type: 'revert', data: { tool: 'a', ok: true } },
        { id: 6, ts: 't', type: 'revert', data: { tool: 'b', ok: true } },
      ];
      mockBackend({
        'GET /v1/tasks/tsk_a': () => {
          reads += 1;
          // letture: 1 iniziale, 2 dopo la risposta..., poi eventi parziali e completi
          if (reads <= 2) return jsonResponse(done());
          if (reads === 3) return jsonResponse(done({ events: [...detail().events, revertEvents[0]] }));
          return jsonResponse(done({ events: [...detail().events, ...revertEvents], reverted_at: '2026-11-30T12:00:00Z', revert_done: true }));
        },
        'GET /v1/tasks/tsk_a/stream': noStream,
        'POST /v1/tasks/tsk_a/revert': () => jsonResponse(done(), 202),
      });
      vi.useFakeTimers({ shouldAdvanceTime: true });
      const onFinished = vi.fn();
      render(<TaskCard taskRef={doneRef} onFinished={onFinished} />);
      fireEvent.click(await screen.findByRole('button', { name: 'Annulla quello che ha fatto' }));
      fireEvent.click(await screen.findByRole('button', { name: 'Annulla le modifiche' }));
      await waitFor(() => expect((screen.getByRole('button', { name: 'Annulla quello che ha fatto' }) as HTMLButtonElement).disabled).toBe(true));
      expect(onFinished).not.toHaveBeenCalled();
      for (let i = 0; i < 4; i++) {
        await act(async () => {
          await vi.advanceTimersByTimeAsync(3000);
        });
      }
      expect(onFinished).toHaveBeenCalledTimes(1);
      expect(screen.getByText(/^Annullate il /)).toBeTruthy();
    });

    it('un 409 compare come errore leggibile', async () => {
      mockBackend({
        'GET /v1/tasks/tsk_a': () => jsonResponse(done()),
        'GET /v1/tasks/tsk_a/stream': noStream,
        'POST /v1/tasks/tsk_a/revert': () => jsonResponse({ detail: { code: 'already_reverted' } }, 409),
      });
      render(<TaskCard taskRef={doneRef} />);
      fireEvent.click(await screen.findByRole('button', { name: 'Annulla quello che ha fatto' }));
      fireEvent.click(await screen.findByRole('button', { name: 'Annulla le modifiche' }));
      await screen.findByText('Le modifiche di questo task sono già state annullate.');
    });

    it('elenca modifiche e annullamenti tra i passi', async () => {
      const events = [
        { id: 1, ts: 't', type: 'effect', data: { tool: 'fs_move', summary: 'Sposto a.txt', reversible: true } },
        { id: 2, ts: 't', type: 'effect', data: { tool: 'mail_send', summary: 'Invio una mail', reversible: false, note: 'Non si richiama' } },
        { id: 3, ts: 't', type: 'revert', data: { tool: 'fs_move', ok: true } },
        { id: 4, ts: 't', type: 'revert', data: { tool: 'fs_write', ok: false, error: 'file cambiato' } },
      ];
      mockBackend({ 'GET /v1/tasks/tsk_a': () => jsonResponse(done({ events })), 'GET /v1/tasks/tsk_a/stream': noStream });
      render(<TaskCard taskRef={doneRef} />);
      fireEvent.click(await screen.findByRole('button', { name: 'Mostra i passi' }));
      expect(screen.getByText('Modifica: Sposto a.txt')).toBeTruthy();
      expect(screen.getByText('annullabile')).toBeTruthy();
      expect(screen.getByText('Modifica: Invio una mail')).toBeTruthy();
      expect(screen.getByText('da annullare a mano')).toBeTruthy();
      expect(screen.getByText('Annullata: fs_move')).toBeTruthy();
      expect(screen.getByText('Non annullata: fs_write — file cambiato')).toBeTruthy();
    });
  });
});

describe('TaskCard: note di avanzamento (ISS-64)', () => {
  it('l\'elenco dei passi mostra la nota del modello sotto il passo, una volta per passo', async () => {
    mockBackend({
      'GET /v1/tasks/tsk_a': () =>
        jsonResponse(
          detail({
            events: [
              { id: 1, ts: '2026-11-30T10:00:01Z', type: 'step', data: { phase: 'end', index: 1, summary: 'Elenco i file', ok: true, note: 'Guardo la cartella.' } },
              { id: 2, ts: '2026-11-30T10:00:02Z', type: 'step', data: { phase: 'end', index: 1, summary: 'Leggo un file', ok: true, note: 'Guardo la cartella.' } },
              { id: 3, ts: '2026-11-30T10:00:03Z', type: 'step', data: { phase: 'end', index: 2, summary: 'Sposto un file', ok: true } },
            ],
          })
        ),
      'GET /v1/tasks/tsk_a/stream': noStream,
    });
    render(<TaskCard taskRef={ref} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Mostra i passi' }));
    expect(screen.getAllByTestId('step-note').map((n) => n.textContent)).toEqual(['Guardo la cartella.']);
  });

  it('con `stepsOpen` l\'elenco parte aperto', async () => {
    mockBackend({ 'GET /v1/tasks/tsk_a': () => jsonResponse(detail()), 'GET /v1/tasks/tsk_a/stream': noStream });
    render(<TaskCard taskRef={ref} stepsOpen />);
    expect(await screen.findByText('Elenco i file')).toBeTruthy();
  });

  it('un task che si ferma su un\'approvazione lo dice alla conversazione, una volta', async () => {
    const onNeedsInput = vi.fn();
    mockBackend({
      'GET /v1/tasks/tsk_a': () => jsonResponse(detail({ status: 'input_required' })),
      'GET /v1/tasks/tsk_a/stream': noStream,
    });
    render(<TaskCard taskRef={ref} onNeedsInput={onNeedsInput} />);
    await screen.findByText('Serve una conferma');
    expect(onNeedsInput).toHaveBeenCalledTimes(1);
  });
});
