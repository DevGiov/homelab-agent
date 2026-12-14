import { describe, expect, it } from 'vitest';
import type { FormattedMessage } from '../api/chat';
import type { TaskSummary } from '../api/tasks';
import { approvalOutcome, formatDuration, groupTaskMessages, isPendingApproval, taskBlockLine } from './taskBlocks';

const msg = (id: string, extra: Partial<FormattedMessage> = {}): FormattedMessage => ({
  id,
  sender: 'assistant',
  content: id,
  timestamp: '10:00',
  ...extra,
});
const user = (id: string, extra: Partial<FormattedMessage> = {}) => msg(id, { sender: 'user', ...extra });
const card = (id: string, taskId = 'tsk_a') => msg(id, { task: { task_id: taskId, status: 'submitted', request: 'x' } });
const approval = (id: string, requestId = 'req_1', taskId = 'tsk_a') =>
  msg(id, { task_id: taskId, execution_trace: [{ tool_name: 'stop_container', approval_required: true, request_id: requestId }] });
const summary = (extra: Partial<TaskSummary> = {}): TaskSummary => ({
  task_id: 'tsk_a',
  thread_id: 't1',
  request: 'x',
  mode: 'act',
  status: 'completed',
  created_at: '2026-12-14T10:00:00Z',
  started_at: '2026-12-14T10:00:02Z',
  finished_at: '2026-12-14T10:00:29Z',
  steps_done: 3,
  ...extra,
});

describe('groupTaskMessages', () => {
  it('senza task i messaggi restano com\'erano, nell\'ordine', () => {
    const items = groupTaskMessages([user('u1'), msg('a1'), user('u2'), msg('a2')], []);
    expect(items.map((i) => i.kind)).toEqual(['message', 'message', 'message', 'message']);
    expect(items.map((i) => i.index)).toEqual([0, 1, 2, 3]);
  });

  it('la scheda, l\'approvazione e il risultato di un task sono un blocco solo, dove sta l\'ultimo', () => {
    const items = groupTaskMessages([user('u1'), card('c1'), approval('p1'), msg('r1', { task_id: 'tsk_a' }), user('u2'), msg('a2')], [summary()]);
    expect(items.map((i) => (i.kind === 'task' ? `task:${i.block.taskId}` : i.message.id))).toEqual(['u1', 'task:tsk_a', 'u2', 'a2']);
    const block = (items[1] as Extract<(typeof items)[number], { kind: 'task' }>).block;
    expect(block.card.id).toBe('c1');
    expect(block.approvals.map((m) => m.id)).toEqual(['p1']);
    expect(block.result?.id).toBe('r1');
    expect(block.summary?.steps_done).toBe(3);
    expect(items[1].index).toBe(3);
  });

  it('un task che lavora ha solo la scheda e un\'approvazione che aspetta resta nel blocco', () => {
    const items = groupTaskMessages([user('u1'), card('c1'), approval('p1')], [summary({ status: 'input_required' })]);
    expect(items.map((i) => i.kind)).toEqual(['message', 'task']);
    const block = (items[1] as Extract<(typeof items)[number], { kind: 'task' }>).block;
    expect(block.result).toBeNull();
    expect(block.approvals).toHaveLength(1);
  });

  it('l\'approvazione si riconosce anche dal registro del task, senza traccia', () => {
    const bare = msg('p1', { task_id: 'tsk_a' });
    const items = groupTaskMessages([card('c1'), bare], [summary({ status: 'input_required', approvals: [{ request_id: 'r', message_id: 'p1', decision: null }] })]);
    const block = (items[0] as Extract<(typeof items)[number], { kind: 'task' }>).block;
    expect(block.approvals.map((m) => m.id)).toEqual(['p1']);
    expect(block.result).toBeNull();
  });

  it('due task sono due blocchi; un messaggio con task_id senza scheda resta un messaggio; le note dell\'utente restano', () => {
    const items = groupTaskMessages(
      [card('c1', 'tsk_a'), card('c2', 'tsk_b'), msg('r2', { task_id: 'tsk_b' }), user('n1', { task_id: 'tsk_a' }), msg('r1', { task_id: 'tsk_a' }), msg('orfano', { task_id: 'tsk_z' })],
      []
    );
    expect(items.map((i) => (i.kind === 'task' ? `task:${i.block.taskId}` : i.message.id))).toEqual(['task:tsk_b', 'n1', 'task:tsk_a', 'orfano']);
  });

  it('un task fallito o annullato ha il suo messaggio finale come risultato', () => {
    const items = groupTaskMessages([card('c1'), msg('r1', { task_id: 'tsk_a', isError: true })], [summary({ status: 'failed' })]);
    const block = (items[0] as Extract<(typeof items)[number], { kind: 'task' }>).block;
    expect(block.result?.id).toBe('r1');
  });
});

describe('isPendingApproval e approvalOutcome', () => {
  const block = (s: TaskSummary | null, result: FormattedMessage | null = null) => ({ summary: s, result });

  it('aspetta finché il task non è finito e nessuno ha deciso', () => {
    expect(isPendingApproval(approval('p1'), block(summary({ status: 'input_required' })))).toBe(true);
    expect(isPendingApproval(approval('p1'), block(null))).toBe(true);
  });

  it('non aspetta più se la decisione è del task, della pagina o se il task è finito', () => {
    const decided = summary({ status: 'working', approvals: [{ request_id: 'req_1', message_id: 'p1', decision: 'approved' }] });
    expect(isPendingApproval(approval('p1'), block(decided))).toBe(false);
    expect(isPendingApproval({ ...approval('p1'), approval_resolved: true }, block(summary({ status: 'input_required' })))).toBe(false);
    expect(isPendingApproval(approval('p1'), block(summary({ status: 'failed' })))).toBe(false);
    expect(isPendingApproval(approval('p1'), block(null, msg('r1')))).toBe(false);
  });

  it('l\'esito viene dal registro del task, per messaggio o per richiesta', () => {
    const s = summary({ approvals: [{ request_id: 'req_1', message_id: 'p1', decision: 'denied' }] });
    expect(approvalOutcome(approval('p1'), s)).toBe('denied');
    expect(approvalOutcome(approval('altro', 'req_1'), s)).toBe('denied');
    expect(approvalOutcome(approval('p2', 'req_9'), s)).toBeNull();
    expect(approvalOutcome(approval('p1'), null)).toBeNull();
  });
});

describe('la riga di sintesi', () => {
  it('con passi, durata e approvazioni', () => {
    expect(taskBlockLine(summary(), 1)).toBe('In background · 3 passi · 27 s · 1 approvazione');
    expect(taskBlockLine(summary({ steps_done: 1 }), 2)).toBe('In background · 1 passo · 27 s · 2 approvazioni');
  });

  it('omette le parti a zero o ignote', () => {
    expect(taskBlockLine(summary({ steps_done: 0, started_at: null }), 0)).toBe('In background');
    expect(taskBlockLine(null, 1)).toBe('In background · 1 approvazione');
  });

  it('dice se il task è fallito o stato annullato', () => {
    expect(taskBlockLine(summary({ status: 'failed', steps_done: 1 }), 1)).toBe('In background · non riuscito · 1 passo · 27 s · 1 approvazione');
    expect(taskBlockLine(summary({ status: 'canceled', steps_done: 0, started_at: null }), 0)).toBe('In background · annullato');
  });

  it('la durata ha minuti e ore', () => {
    expect(formatDuration('2026-12-14T10:00:00Z', '2026-12-14T10:02:05Z')).toBe('2 min 5 s');
    expect(formatDuration('2026-12-14T10:00:00Z', '2026-12-14T10:03:00Z')).toBe('3 min');
    expect(formatDuration('2026-12-14T10:00:00Z', '2026-12-14T11:05:00Z')).toBe('1 h 5 min');
    expect(formatDuration('2026-12-14T10:00:00Z', '2026-12-14T10:00:00Z')).toBeNull();
    expect(formatDuration(null, '2026-12-14T10:00:00Z')).toBeNull();
  });
});
