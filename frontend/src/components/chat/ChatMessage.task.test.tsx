import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { FormattedMessage } from '../../api/chat';
import { jsonResponse, mockBackend } from '../../test/backend';
import { ChatMessage } from './ChatMessage';

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const models = { defaultModel: null } as never;
const base = { sender: 'assistant', timestamp: '10:00' } as const;

const renderMessage = (msg: FormattedMessage) =>
  render(
    <ChatMessage
      message={msg}
      threadId="t1"
      isLast={false}
      isLoading={false}
      isPaused={false}
      actions={{ onExecutePlan: () => {}, onOpenImage: () => {} }}
      models={models}
      editDefaults={{ mode: 'auto', model: null }}
    />,
  );

describe('ChatMessage — task', () => {
  it('un messaggio con task mostra la scheda con il testo breve', async () => {
    mockBackend({ 'GET /v1/tasks/tsk_a': () => jsonResponse({ task_id: 'tsk_a', status: 'submitted', request: 'x', steps_done: 0, events: [] }) });
    renderMessage({ ...base, id: 'a1', content: 'Ci penso io.', task: { task_id: 'tsk_a', status: 'submitted', request: 'x' } });
    expect(screen.getByTestId('task-card')).toBeTruthy();
    expect(screen.getByText('Ci penso io.')).toBeTruthy();
    expect(screen.getByText('In coda')).toBeTruthy();
  });

  it('un messaggio con solo task_id (il risultato) resta testo normale', () => {
    renderMessage({ ...base, id: 'a2', content: 'Ecco il risultato', task_id: 'tsk_a' });
    expect(screen.queryByTestId('task-card')).toBeNull();
    expect(screen.getByText('Ecco il risultato')).toBeTruthy();
  });
});
