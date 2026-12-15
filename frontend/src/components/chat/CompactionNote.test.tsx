import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { FormattedMessage } from '../../api/chat';
import type { CompactionNote as Note } from '../../api/threadContext';
import type { ModelCatalog } from '../../hooks/useModelCatalog';
import { CompactionNote } from './CompactionNote';
import { MessageList } from './MessageList';
import { placeCompactions } from '../../utils/compactionPlacement';
import { groupTaskMessages } from '../../utils/taskBlocks';

vi.mock('./ChatMessage', () => ({ ChatMessage: ({ message }: { message: FormattedMessage }) => <div data-testid="message">{message.id}</div> }));
vi.mock('./TaskBlock', () => ({ TaskBlock: ({ block }: { block: { taskId: string } }) => <div data-testid="task">{block.taskId}</div> }));

const note = (over: Partial<Note> = {}): Note => ({
  id: 1,
  at: '2026-12-15T10:32:00Z',
  trigger: 'auto',
  folded: 34,
  covered: 34,
  after_message_id: 'u1',
  summary: 'Il NAS ha IP 192.168.1.20.\nSi usa Debian 12.',
  ...over,
});

const msg = (id: string, sender: 'user' | 'assistant' = 'user', extra: Partial<FormattedMessage> = {}): FormattedMessage => ({ id, sender, content: id, timestamp: '', ...extra });

beforeEach(() => {
  Element.prototype.scrollIntoView = vi.fn();
});
afterEach(cleanup);

describe('nota di ripiegamento', () => {
  it('è chiusa: dice quanti messaggi e quando, e il riepilogo non si vede', () => {
    render(<CompactionNote note={note()} />);
    const button = screen.getByRole('button', { name: /Conversazione riassunta: 34 messaggi/ });
    expect(button.getAttribute('aria-expanded')).toBe('false');
    expect(button.textContent).toMatch(/\d{1,2}[:.]\d{2}/);
    expect(screen.queryByText(/Il NAS ha IP/)).toBeNull();
  });

  it('si apre sul testo del riepilogo e si richiude', () => {
    render(<CompactionNote note={note()} />);
    const button = screen.getByRole('button');
    fireEvent.click(button);
    expect(button.getAttribute('aria-expanded')).toBe('true');
    expect(screen.getByText(/Il NAS ha IP 192.168.1.20/).textContent).toContain('Debian 12');
    fireEvent.click(button);
    expect(screen.queryByText(/Il NAS ha IP/)).toBeNull();
  });

  it('un solo messaggio è al singolare, e a mano o automatico è segnato', () => {
    render(<CompactionNote note={note({ folded: 1, trigger: 'manual' })} />);
    expect(screen.getByRole('button').textContent).toContain('1 messaggio');
    expect(screen.getByTestId('compaction-note').getAttribute('data-trigger')).toBe('manual');
  });
});

const models = {} as ModelCatalog;
const list = (messages: FormattedMessage[], compactions: Note[]) =>
  render(
    <MessageList
      messages={messages}
      threadId="t1"
      isLoading={false}
      isPaused={false}
      actions={{ onExecutePlan: vi.fn(), onOpenImage: vi.fn() }}
      models={models}
      editDefaults={{ mode: 'auto', model: null }}
      compactions={compactions}
    />,
  );

const order = () => Array.from(document.querySelectorAll('[data-testid="message"], [data-testid="compaction-note"], [data-testid="task"]')).map((el) => el.getAttribute('data-testid') === 'compaction-note' ? `nota:${el.textContent?.match(/\d+/)?.[0]}` : el.textContent);

describe('le note nella conversazione', () => {
  it('stanno dopo il messaggio che citano, e sopravvivono a una rilettura (stessi dati, stesso posto)', () => {
    const messages = [msg('u1'), msg('a1', 'assistant'), msg('u2'), msg('a2', 'assistant')];
    const { unmount } = list(messages, [note({ id: 1, folded: 12, after_message_id: 'u2' })]);
    expect(order()).toEqual(['u1', 'a1', 'u2', 'nota:12', 'a2']);
    unmount();
    list(messages, [note({ id: 1, folded: 12, after_message_id: 'u2' })]);
    expect(order()).toEqual(['u1', 'a1', 'u2', 'nota:12', 'a2']);
  });

  it('più note, anche dopo lo stesso messaggio, in ordine', () => {
    list([msg('u1'), msg('a1', 'assistant')], [note({ id: 1, folded: 4, after_message_id: 'a1' }), note({ id: 2, folded: 6, after_message_id: 'a1' })]);
    expect(order()).toEqual(['u1', 'a1', 'nota:4', 'nota:6']);
  });

  it('una nota il cui messaggio non c\'è più sta in fondo', () => {
    list([msg('u1'), msg('a1', 'assistant')], [note({ after_message_id: 'sparito' }), note({ id: 2, folded: 7, after_message_id: null })]);
    expect(order()).toEqual(['u1', 'a1', 'nota:34', 'nota:7']);
  });

  it('una nota dopo un messaggio di un task sta dopo il blocco del task', () => {
    const messages = [
      msg('u1'),
      msg('card', 'assistant', { task: { task_id: 'T1', status: 'running', request: 'x' } as unknown as FormattedMessage['task'] }),
      msg('result', 'assistant', { task_id: 'T1' }),
      msg('u2'),
    ];
    const items = groupTaskMessages(messages, []);
    expect(placeCompactions(messages, items, [note({ after_message_id: 'result' })]).after.get(1)).toHaveLength(1);
    list(messages, [note({ after_message_id: 'result' })]);
    expect(order()).toEqual(['u1', 'T1', 'nota:34', 'u2']);
  });

  it('senza note la lista è quella di prima', () => {
    list([msg('u1'), msg('a1', 'assistant')], []);
    expect(order()).toEqual(['u1', 'a1']);
    expect(screen.queryByTestId('compaction-note')).toBeNull();
  });
});
