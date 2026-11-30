import { afterEach, describe, expect, it, vi } from 'vitest';
import { jsonResponse, mockBackend, sseResponse } from '../test/backend';
import { addTaskNote, cancelTask, getTask, listTasks, pauseTask, resumeTask, revertTask, streamTask } from './tasks';

afterEach(() => vi.unstubAllGlobals());

describe('api/tasks', () => {
  it('elenca i task con filtro di stato e conversazione', async () => {
    const { requests } = mockBackend({ 'GET /v1/tasks': () => jsonResponse([]) });
    await listTasks({ status: 'active' });
    await listTasks({ status: 'all', threadId: 't 1' });
    expect(requests[0].search).toBe('?status=active');
    expect(requests[1].search).toBe('?status=all&thread_id=t+1');
  });

  it('legge il dettaglio e invia i comandi', async () => {
    const summary = { task_id: 'tsk_a', status: 'paused' };
    const { requests } = mockBackend({
      'GET /v1/tasks/tsk_a': () => jsonResponse({ ...summary, events: [] }),
      'POST /v1/tasks/tsk_a/pause': () => jsonResponse(summary),
      'POST /v1/tasks/tsk_a/resume': () => jsonResponse(summary),
      'POST /v1/tasks/tsk_a/cancel': () => jsonResponse(summary),
    });
    expect((await getTask('tsk_a')).events).toEqual([]);
    await pauseTask('tsk_a');
    await resumeTask('tsk_a');
    await cancelTask('tsk_a');
    expect(requests.map((r) => `${r.method} ${r.path}`)).toEqual([
      'GET /v1/tasks/tsk_a',
      'POST /v1/tasks/tsk_a/pause',
      'POST /v1/tasks/tsk_a/resume',
      'POST /v1/tasks/tsk_a/cancel',
    ]);
  });

  it('mappa i 409 in messaggi italiani leggibili', async () => {
    mockBackend({
      'POST /v1/tasks/tsk_a/cancel': () => jsonResponse({ detail: { code: 'task_finished' } }, 409),
      'POST /v1/tasks/tsk_a/resume': () => jsonResponse({ detail: { code: 'not_paused' } }, 409),
      'POST /v1/tasks/tsk_a/pause': () => jsonResponse({ detail: 'boom' }, 500),
    });
    await expect(cancelTask('tsk_a')).rejects.toMatchObject({ status: 409, message: 'Il task è già finito.' });
    await expect(resumeTask('tsk_a')).rejects.toMatchObject({ status: 409, message: 'Il task non è in pausa.' });
    await expect(pauseTask('tsk_a')).rejects.toMatchObject({ status: 500, message: 'boom' });
  });

  it('legge gli eventi dello stream', async () => {
    mockBackend({ 'GET /v1/tasks/tsk_a/stream': () => sseResponse([{ type: 'step', phase: 'start' }, { type: 'final' }, '[DONE]']) });
    const seen: string[] = [];
    await streamTask('tsk_a', (e) => seen.push(e.type));
    expect(seen).toEqual(['step', 'final']);
  });

  it('invia la nota con il testo nel corpo e mappa il 409 task_finished', async () => {
    const { requests } = mockBackend({ 'POST /v1/tasks/tsk_a/notes': () => jsonResponse({ task_id: 'tsk_a', status: 'working' }) });
    await addTaskNote('tsk_a', 'Usa la cartella nuova');
    expect(requests[0].method).toBe('POST');
    expect(requests[0].path).toBe('/v1/tasks/tsk_a/notes');
    expect(requests[0].body).toEqual({ text: 'Usa la cartella nuova' });
    mockBackend({ 'POST /v1/tasks/tsk_a/notes': () => jsonResponse({ detail: { code: 'task_finished' } }, 409) });
    await expect(addTaskNote('tsk_a', 'x')).rejects.toMatchObject({
      status: 409,
      message: 'Il task è già finito: scrivi un messaggio nuovo.',
    });
  });
});

describe('api/tasks revert', () => {
  it('invia POST /revert e restituisce il riepilogo', async () => {
    const { requests } = mockBackend({
      'POST /v1/tasks/tsk_a/revert': () => jsonResponse({ task_id: 'tsk_a', status: 'completed', effects: { total: 3, reversible: 2 } }, 202),
    });
    const out = await revertTask('tsk_a');
    expect(out.effects?.reversible).toBe(2);
    expect(requests.map((r) => `${r.method} ${r.path}`)).toEqual(['POST /v1/tasks/tsk_a/revert']);
  });

  it('mappa i 409 dell\'annullamento in messaggi italiani', async () => {
    const codes = ['task_active', 'already_reverted', 'nothing_to_revert'];
    const messages: string[] = [];
    for (const code of codes) {
      mockBackend({ 'POST /v1/tasks/tsk_a/revert': () => jsonResponse({ detail: { code } }, 409) });
      await revertTask('tsk_a').catch((e) => messages.push(e.message));
    }
    expect(messages).toEqual([
      'Il task è ancora in corso: fermalo prima di annullare le modifiche.',
      'Le modifiche di questo task sono già state annullate.',
      'Il task non ha modifiche che si possano annullare.',
    ]);
  });
});
