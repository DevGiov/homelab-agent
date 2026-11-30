import { describe, expect, it } from 'vitest';
import { adaptChatResponseToMessage } from './messageAdapter';

describe('adaptChatResponseToMessage — task', () => {
  const task = { task_id: 'tsk_a1', status: 'submitted' as const, request: 'fai' };

  it('porta task e task_id sul messaggio', () => {
    const msg = adaptChatResponseToMessage({ thread_id: 't', mode: 'task', response: 'Ci penso io', task });
    expect(msg.task).toEqual(task);
    expect(msg.task_id).toBe('tsk_a1');
  });

  it('il task_id di un messaggio di cronologia resta, senza scheda', () => {
    const msg = adaptChatResponseToMessage({ thread_id: 't', mode: 'act', response: 'fatto', task_id: 'tsk_a1' });
    expect(msg.task).toBeUndefined();
    expect(msg.task_id).toBe('tsk_a1');
  });
});
