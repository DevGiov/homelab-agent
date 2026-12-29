import { describe, expect, it, vi } from 'vitest';
import { newThreadId } from './ids';

describe('newThreadId', () => {
  it('due conversazioni nate nello stesso istante restano due', () => {
    vi.spyOn(Date, 'now').mockReturnValue(1000);
    const ids = new Set(Array.from({ length: 50 }, newThreadId));
    vi.restoreAllMocks();
    expect(ids.size).toBe(50);
    expect([...ids][0]).toMatch(/^thread_1000_[0-9a-f]{12}$/);
  });
});
