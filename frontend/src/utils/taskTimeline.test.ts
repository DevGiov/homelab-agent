import { describe, expect, it } from 'vitest';
import type { TaskEvent } from '../api/tasks';
import { buildTimeline, stepCount, taskNotes } from './taskTimeline';

let n = 0;
const ev = (type: string, data: Record<string, unknown>): TaskEvent => ({ id: ++n, ts: `2026-12-14T10:00:${String(n).padStart(2, '0')}Z`, type, data });
const step = (phase: string, index: number, tool: string, extra: Record<string, unknown> = {}) =>
  ev('step', { phase, index, tool, summary: `${tool}()`, ok: phase === 'end' ? true : null, ...extra });

describe('buildTimeline', () => {
  it('unisce inizio e fine di un passo: anteprime, durata e nota dall\'una o dall\'altra', () => {
    const items = buildTimeline(
      [
        step('start', 1, 'web_search', { args_preview: '{"query": "meteo"}', note: 'Cerco il meteo.' }),
        step('end', 1, 'web_search', { result_preview: '{"hits": 3}', duration_ms: 1200 }),
      ],
      'completed'
    );
    expect(items).toHaveLength(1);
    expect(items[0]).toMatchObject({ kind: 'step', state: 'done', argsPreview: '{"query": "meteo"}', resultPreview: '{"hits": 3}', durationMs: 1200, note: 'Cerco il meteo.' });
  });

  it('il numero di immagini arriva con la fine del passo', () => {
    const items = buildTimeline([step('start', 1, 'shop_get'), step('end', 1, 'shop_get', { images: 3 }), step('end', 2, 'altro', { images: 0 })], 'completed');
    expect(items.map((i) => i.kind === 'step' && i.images)).toEqual([3, undefined]);
  });

  it('un passo non riuscito, e uno solo con la fine (passo ripreso dopo un\'approvazione)', () => {
    const items = buildTimeline([step('start', 1, 'a'), ev('step', { phase: 'end', index: 1, tool: 'a', summary: 'a()', ok: false }), step('end', 2, 'b')], 'completed');
    expect(items.map((i) => i.kind === 'step' && i.state)).toEqual(['failed', 'done']);
  });

  it('eventi vecchi senza anteprime né durata si leggono lo stesso', () => {
    const [old] = buildTimeline([step('start', 1, 'a'), step('end', 1, 'a')], 'completed');
    expect(old).toMatchObject({ kind: 'step', tool: 'a', summary: 'a()', state: 'done' });
    expect(old).not.toHaveProperty('argsPreview', expect.anything());
    expect((old as { durationMs?: number }).durationMs).toBeUndefined();
  });

  it('passi in parallelo con lo stesso indice si accoppiano per tool', () => {
    const items = buildTimeline([step('start', 3, 'a'), step('start', 3, 'b'), step('end', 3, 'b'), step('end', 3, 'a')], 'completed');
    expect(items.map((i) => i.kind === 'step' && `${i.tool}:${i.state}`)).toEqual(['a:done', 'b:done']);
  });

  it('un passo aperto: in corso se il task lavora, interrotto se è finito, in attesa con un\'approvazione da decidere', () => {
    const open = [step('start', 1, 'a')];
    expect((buildTimeline(open, 'working')[0] as { state: string }).state).toBe('running');
    expect((buildTimeline(open, 'failed')[0] as { state: string }).state).toBe('interrupted');
    const waiting = buildTimeline([...open, ev('approval', { request_id: 'r1', message_id: 'm1' })], 'input_required');
    expect((waiting[0] as { state: string }).state).toBe('waiting');
    const decided = buildTimeline([...open, ev('approval', { request_id: 'r1', message_id: 'm1' }), ev('approval', { request_id: 'r1', decision: 'denied' })], 'working');
    expect((decided[0] as { state: string }).state).toBe('running');
  });

  it('una richiesta di approvazione e la sua decisione sono una riga sola', () => {
    const items = buildTimeline([ev('approval', { request_id: 'r1', message_id: 'm1' }), ev('approval', { request_id: 'r1', decision: 'approved' })], 'working');
    expect(items).toEqual([expect.objectContaining({ kind: 'approval', requestId: 'r1', messageId: 'm1', decision: 'approved' })]);
  });

  it('effetti con lo stato di annullamento, note dell\'utente, cambi di stato, annullamenti; il resto no', () => {
    const effect = ev('effect', { summary: 'Crea evento', tool: 'create_event', reversible: true });
    const items = buildTimeline(
      [
        ev('status', { status: 'working' }),
        effect,
        ev('note', { text: 'Usa la cartella nuova', source: 'web' }),
        ev('revert', { tool: 'delete_event', ok: true, effect: effect.id }),
        ev('job', { job_id: 'j1' }),
        ev('status', { status: 'failed', reason: 'errore' }),
      ],
      'failed'
    );
    expect(items.map((i) => i.kind)).toEqual(['status', 'effect', 'note', 'revert', 'status']);
    expect(items[1]).toMatchObject({ summary: 'Crea evento', reversible: true, undone: true });
    expect(taskNotes(items).map((i) => i.text)).toEqual(['Usa la cartella nuova']);
    expect(items[4]).toMatchObject({ status: 'failed', reason: 'errore' });
  });

  it('stepCount conta solo i passi chiusi', () => {
    const items = buildTimeline([step('start', 1, 'a'), step('end', 1, 'a'), step('start', 2, 'b')], 'working');
    expect(stepCount(items)).toBe(1);
  });
});
