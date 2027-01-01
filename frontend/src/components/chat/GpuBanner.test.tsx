import { act, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { getGpuStatus } from '../../api/providers';
import { GPU_POLL_MS } from '../../hooks/useGpuStatus';
import { fallbackNotice, providerRedo } from '../../utils/chatMessages';
import { GpuBanner } from './GpuBanner';

vi.mock('../../api/providers', () => ({ getGpuStatus: vi.fn() }));
const status = vi.mocked(getGpuStatus);
const busy = { busy: true, message: 'GPU occupata da una sessione di gioco', cloud: { provider: 'nuvola', model: 'm-1' } };

describe('GpuBanner', () => {
  beforeEach(() => void vi.useFakeTimers({ shouldAdvanceTime: true }));
  afterEach(() => void vi.useRealTimers());

  it('dice chi risponde e sparisce a fine partita', async () => {
    status.mockResolvedValueOnce(busy).mockResolvedValue({ busy: false });
    render(<GpuBanner />);
    expect((await screen.findByRole('status')).textContent).toContain('risponde m-1 (nuvola), che non può usare dati privati e ha un costo');
    await act(() => vi.advanceTimersByTimeAsync(GPU_POLL_MS));
    await waitFor(() => expect(screen.queryByRole('status')).toBeNull());
  });

  it('senza un cloud attivo lo dice, e un errore non mostra niente', async () => {
    status.mockResolvedValue({ ...busy, cloud: null });
    const { unmount } = render(<GpuBanner />);
    expect((await screen.findByRole('status')).textContent).toContain('Nessun modello cloud è attivo');
    unmount();
    status.mockRejectedValue(new Error('spento'));
    render(<GpuBanner />);
    await act(() => vi.advanceTimersByTimeAsync(10));
    expect(screen.queryByRole('status')).toBeNull();
  });
});

describe('risposta data dal cloud per la GPU occupata', () => {
  const note = { from: 'locale', to: 'nuvola', reason: 'gpu' as const };

  it('è segnata, e non offre di rifarla con il provider che non può rispondere', () => {
    expect(fallbackNotice(note)).toBe('GPU occupata da un gioco: risposta da nuvola invece di locale.');
    expect(providerRedo({ id: 'a', sender: 'assistant', content: 'x', fallbacks: [note] } as never)).toBeNull();
  });
});
