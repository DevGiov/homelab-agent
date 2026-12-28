import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const getSection = vi.fn();
vi.mock('../api/settings', () => ({ getSection: (...args: unknown[]) => getSection(...args) }));

import { resetDelegationDefaultForTests, useDelegationMode } from './useDelegationMode';

const settingsWith = (web: string) => ({ delegation_web: { value: web, source: 'ui' } });

beforeEach(() => {
  localStorage.clear();
  resetDelegationDefaultForTests();
  getSection.mockReset();
  getSection.mockResolvedValue(settingsWith('auto'));
});

describe('useDelegationMode', () => {
  it('senza una scelta mostra il predefinito della Web UI e non manda niente', async () => {
    getSection.mockResolvedValue(settingsWith('never'));
    const { result } = renderHook(() => useDelegationMode());
    await waitFor(() => expect(result.current[0]).toBe('never'));
    expect(result.current[1]).toBeUndefined();
    expect(getSection).toHaveBeenCalledWith('tasks');
  });

  it('una lettura fallita (quella di prima del login) si riprova al prossimo montaggio', async () => {
    getSection.mockRejectedValueOnce(new Error('401'));
    getSection.mockResolvedValue(settingsWith('never'));
    const first = renderHook(() => useDelegationMode());
    await waitFor(() => expect(getSection).toHaveBeenCalledTimes(1));
    await act(async () => {});
    first.unmount();

    const { result } = renderHook(() => useDelegationMode());
    await waitFor(() => expect(result.current[0]).toBe('never'));
  });

  it('una scelta diversa dal predefinito si manda, si salva e arriva a tutti i componenti', async () => {
    const bar = renderHook(() => useDelegationMode());
    const other = renderHook(() => useDelegationMode());
    await waitFor(() => expect(getSection).toHaveBeenCalled());

    act(() => other.result.current[2]('always'));

    expect(bar.result.current[0]).toBe('always');
    expect(bar.result.current[1]).toBe('always');
    expect(localStorage.getItem('homelab_delegation_mode')).toBe('always');
  });

  it('scegliere il predefinito toglie la scelta: la chat torna a seguire le impostazioni', async () => {
    localStorage.setItem('homelab_delegation_mode', 'never');
    const { result } = renderHook(() => useDelegationMode());
    await waitFor(() => expect(getSection).toHaveBeenCalled());
    expect(result.current[1]).toBe('never');

    act(() => result.current[2]('auto'));

    expect(result.current[0]).toBe('auto');
    expect(result.current[1]).toBeUndefined();
    expect(localStorage.getItem('homelab_delegation_mode')).toBeNull();
  });

  it('scarta un valore salvato sconosciuto e, con le impostazioni illeggibili, mostra auto senza mandare niente', async () => {
    localStorage.setItem('homelab_delegation_mode', 'boh');
    getSection.mockRejectedValue(new Error('offline'));
    const { result } = renderHook(() => useDelegationMode());
    await waitFor(() => expect(getSection).toHaveBeenCalled());
    expect(result.current[0]).toBe('auto');
    expect(result.current[1]).toBeUndefined();
  });
});
