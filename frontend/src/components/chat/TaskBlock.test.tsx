import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import type { FormattedMessage } from '../../api/chat';
import type { TaskSummary } from '../../api/tasks';
import { jsonResponse, mockBackend } from '../../test/backend';
import { MessageList } from './MessageList';

beforeAll(() => {
  // jsdom non ha scrollIntoView
  Element.prototype.scrollIntoView = vi.fn();
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const models = { defaultModel: null } as never;
const msg = (id: string, content: string, extra: Partial<FormattedMessage> = {}): FormattedMessage => ({
  id,
  sender: 'assistant',
  content,
  timestamp: '10:00',
  ...extra,
});
const user = (id: string, content: string) => msg(id, content, { sender: 'user' });
const card = msg('c1', 'Ci penso io: ti scrivo qui quando ho finito.', { task: { task_id: 'tsk_a', status: 'submitted', request: 'Riordina le note' } });
const approvalMessage = (id: string, requestId: string) =>
  msg(id, 'Confermi lo stop del container 101?', {
    task_id: 'tsk_a',
    execution_trace: [{ tool_name: 'stop_container', approval_required: true, request_id: requestId, command_preview: 'stop 101' }],
  });
const result = msg('r1', 'Ho riordinato le note.', { task_id: 'tsk_a' });

const summary = (extra: Partial<TaskSummary> = {}): TaskSummary => ({
  task_id: 'tsk_a',
  thread_id: 't1',
  request: 'Riordina le note',
  mode: 'act',
  status: 'completed',
  created_at: '2026-12-14T10:00:00Z',
  started_at: '2026-12-14T10:00:02Z',
  finished_at: '2026-12-14T10:00:29Z',
  steps_done: 3,
  ...extra,
});

const detail = (extra: Partial<TaskSummary> = {}) => ({
  ...summary(extra),
  events: [
    { id: 1, ts: '2026-12-14T10:00:03Z', type: 'step', data: { phase: 'end', index: 1, summary: 'Elenco le note', ok: true, note: 'Guardo le note.' } },
  ],
});

const backend = (task: Record<string, unknown>) =>
  mockBackend({
    'GET /v1/tasks/tsk_a': () => jsonResponse(task),
    'GET /v1/tasks/tsk_a/stream': () => jsonResponse({ detail: 'no' }, 404),
    'POST /v1/approvals/req_1/resolve': () => jsonResponse({ request_id: 'req_1', status: 'approved' }),
  });

const renderList = (messages: FormattedMessage[], tasks: TaskSummary[] = []) =>
  render(
    <MessageList
      messages={messages}
      taskSummaries={tasks}
      threadId="t1"
      isLoading={false}
      isPaused={false}
      actions={{ onExecutePlan: () => {}, onOpenImage: () => {} }}
      models={models}
      editDefaults={{ mode: 'auto', model: null }}
    />,
  );

describe('MessageList: un blocco per richiesta in background', () => {
  it('senza task i messaggi sono quelli di sempre', () => {
    renderList([user('u1', 'Ciao'), msg('a1', 'Ciao a te')]);
    expect(screen.getByText('Ciao')).toBeTruthy();
    expect(screen.getByText('Ciao a te')).toBeTruthy();
    expect(screen.queryByTestId('task-block')).toBeNull();
  });

  it('un task che lavora mostra la scheda con lo stato vivo e nessuna riga chiusa', async () => {
    backend(detail({ status: 'working', steps_done: 1 }));
    renderList([user('u1', 'Riordina le note'), card], [summary({ status: 'working', steps_done: 1, finished_at: null })]);
    expect(screen.getByTestId('task-card')).toBeTruthy();
    expect(screen.getByText('Ci penso io: ti scrivo qui quando ho finito.')).toBeTruthy();
    expect(screen.queryByText(/^In background/)).toBeNull();
    expect(await screen.findByText('In corso')).toBeTruthy();
  });

  it('a task finito resta il solo risultato, con una riga chiusa sopra che riassume passi, durata e approvazioni', () => {
    backend(detail());
    const approved = summary({ approvals: [{ request_id: 'req_1', message_id: 'p1', decision: 'approved' }] });
    renderList([user('u1', 'Riordina le note'), card, approvalMessage('p1', 'req_1'), result], [approved]);

    expect(screen.getByText('Ho riordinato le note.')).toBeTruthy();
    const line = screen.getByRole('button', { name: 'In background · 3 passi · 27 s · 1 approvazione' });
    expect(line.getAttribute('aria-expanded')).toBe('false');
    // Né la scheda né l'approvazione stanno in vista
    expect(screen.queryByTestId('task-card')).toBeNull();
    expect(screen.queryByText('Confermi lo stop del container 101?')).toBeNull();
    expect(screen.queryByText('Ci penso io: ti scrivo qui quando ho finito.')).toBeNull();
  });

  it('un blocco chiuso ha il link "Dettagli" alla pagina del task, e aperto non lo ripete', () => {
    backend(detail());
    renderList([user('u1', 'Riordina le note'), card, result], [summary()]);
    const link = screen.getByRole('link', { name: 'Dettagli' });
    expect(link.getAttribute('href')).toBe('/attivita/tsk_a');
    fireEvent.click(screen.getByRole('button', { name: /^In background/ }));
    expect(screen.getAllByRole('link', { name: 'Dettagli' })).toHaveLength(1);
  });

  it('la riga si apre: scheda con i passi e le note, approvazioni con il loro esito', async () => {
    backend(detail());
    const approved = summary({ approvals: [{ request_id: 'req_1', message_id: 'p1', decision: 'approved' }] });
    renderList([user('u1', 'Riordina le note'), card, approvalMessage('p1', 'req_1'), result], [approved]);

    fireEvent.click(screen.getByRole('button', { name: /^In background/ }));

    const details = screen.getByTestId('task-block-details');
    expect(within(details).getByTestId('task-card')).toBeTruthy();
    expect(within(details).getByText('Ci penso io: ti scrivo qui quando ho finito.')).toBeTruthy();
    const row = within(details).getByTestId('approval-row');
    expect(row.textContent).toContain('stop 101');
    expect(row.textContent).toContain('approvata');
    // L'approvazione già decisa non ha più i pulsanti
    expect(screen.queryByRole('button', { name: 'Sì' })).toBeNull();
    // L'elenco dei passi è aperto e porta la nota del modello
    expect(await screen.findByText('Elenco le note')).toBeTruthy();
    expect(screen.getByTestId('step-note').textContent).toBe('Guardo le note.');
    expect(screen.getByText('Ho riordinato le note.')).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: /^In background/ }));
    expect(screen.queryByTestId('task-block-details')).toBeNull();
  });

  it.each([
    ['denied', 'rifiutata'],
    ['expired', 'scaduta'],
    ['canceled', 'annullata con il task'],
  ] as const)('l\'esito %s dell\'approvazione si legge nel dettaglio', (decision, label) => {
    backend(detail());
    renderList(
      [card, approvalMessage('p1', 'req_1'), result],
      [summary({ approvals: [{ request_id: 'req_1', message_id: 'p1', decision }] })]
    );
    fireEvent.click(screen.getByRole('button', { name: /^In background/ }));
    expect(screen.getByTestId('approval-row').textContent).toContain(label);
  });

  it('un\'approvazione che aspetta resta in vista, in cima al blocco, con i suoi pulsanti', () => {
    backend(detail({ status: 'input_required' }));
    const waiting = summary({
      status: 'input_required',
      finished_at: null,
      approvals: [{ request_id: 'req_1', message_id: 'p1', decision: null }],
    });
    renderList([user('u1', 'Riordina le note'), card, approvalMessage('p1', 'req_1')], [waiting]);

    const block = screen.getByTestId('task-block');
    // La scheda compatta di ogni richiesta, anche di un task: il testo del messaggio non si mostra
    expect(within(block).queryByText('Confermi lo stop del container 101?')).toBeNull();
    expect(within(block).getByTestId('approval-question').textContent).toBe('Uso stop_container?');
    expect(within(block).getByRole('button', { name: 'Sì' })).toBeTruthy();
    // La scheda del task sta sotto l'approvazione
    expect(block.textContent!.indexOf('Uso stop_container?')).toBeLessThan(block.textContent!.indexOf('Ci penso io'));
  });

  it('decisa per il server (`approval_state`): non è più in cima, anche se il registro del task non lo sa ancora', () => {
    backend(detail({ status: 'working' }));
    const decided = { ...approvalMessage('p1', 'req_1'), approval_state: { request_id: 'req_1', status: 'denied' as const, question: 'Fermo il container 101?' } };
    renderList([card, decided], [summary({ status: 'working', finished_at: null, approvals: [{ request_id: 'req_1', message_id: 'p1', decision: null }] })]);
    expect(screen.queryByRole('button', { name: 'Sì' })).toBeNull();
  });

  it('nel dettaglio di un blocco chiuso la richiesta si legge con la sua domanda, con l\'esito del server', () => {
    backend(detail());
    const decided = { ...approvalMessage('p1', 'req_1'), approval_state: { request_id: 'req_1', status: 'gone' as const, question: 'Fermo il container 101?' } };
    renderList([card, decided, result], [summary()]);
    fireEvent.click(screen.getByRole('button', { name: /^In background/ }));
    expect(screen.getByTestId('approval-row').textContent).toBe('Approvazione: Fermo il container 101 — chiusa');
  });

  it('un\'approvazione scaduta o decisa non è più in cima: il task finito ha il suo risultato e la sua riga', () => {
    backend(detail({ status: 'failed' }));
    const error = msg('r1', 'Il task non è andato a buon fine: approvazione scaduta', { task_id: 'tsk_a', isError: true });
    renderList(
      [card, approvalMessage('p1', 'req_1'), error],
      [summary({ status: 'failed', steps_done: 0, approvals: [{ request_id: 'req_1', message_id: 'p1', decision: 'expired' }] })]
    );
    expect(screen.getByText('Il task non è andato a buon fine: approvazione scaduta')).toBeTruthy();
    expect(screen.getByRole('button', { name: 'In background · non riuscito · 27 s · 1 approvazione' })).toBeTruthy();
    expect(screen.queryByText('Confermi lo stop del container 101?')).toBeNull();
  });

  it('un task annullato mostra il suo messaggio finale allo stesso modo', () => {
    backend(detail({ status: 'canceled' }));
    const canceled = msg('r1', 'Annullato. Aveva già fatto 2 passi.', { task_id: 'tsk_a' });
    renderList([card, canceled], [summary({ status: 'canceled', steps_done: 2 })]);
    expect(screen.getByText('Annullato. Aveva già fatto 2 passi.')).toBeTruthy();
    expect(screen.getByRole('button', { name: 'In background · annullato · 2 passi · 27 s' })).toBeTruthy();
  });

  it('i messaggi senza task restano dov\'erano, anche fra due blocchi', () => {
    backend(detail());
    const second = msg('c2', 'Ci penso io (2).', { task: { task_id: 'tsk_b', status: 'completed', request: 'altro' } });
    renderList(
      [user('u1', 'prima'), card, result, user('u2', 'domanda veloce'), msg('a2', 'risposta veloce'), second, msg('r2', 'secondo risultato', { task_id: 'tsk_b' })],
      [summary(), { ...summary(), task_id: 'tsk_b' }]
    );
    const text = screen.getByRole('region', { name: 'Messaggi' }).textContent!;
    const order = ['prima', 'Ho riordinato le note.', 'domanda veloce', 'risposta veloce', 'secondo risultato'].map((t) => text.indexOf(t));
    expect(order.every((i) => i >= 0)).toBe(true);
    expect([...order].sort((a, b) => a - b)).toEqual(order);
    expect(screen.getAllByTestId('task-block')).toHaveLength(2);
  });
});
