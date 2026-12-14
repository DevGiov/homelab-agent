import { act, renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it } from 'vitest';
import { useDelegationMode } from './useDelegationMode';

beforeEach(() => localStorage.clear());

describe('useDelegationMode', () => {
  it('parte da "auto" e propaga la scelta a tutti i componenti montati, salvandola', () => {
    const bar = renderHook(() => useDelegationMode());
    const other = renderHook(() => useDelegationMode());
    expect(bar.result.current[0]).toBe('auto');

    act(() => other.result.current[1]('never'));

    expect(bar.result.current[0]).toBe('never');
    expect(localStorage.getItem('homelab_delegation_mode')).toBe('never');
  });

  it('ritrova la scelta salvata e scarta un valore sconosciuto', () => {
    localStorage.setItem('homelab_delegation_mode', 'always');
    expect(renderHook(() => useDelegationMode()).result.current[0]).toBe('always');
    localStorage.setItem('homelab_delegation_mode', 'boh');
    expect(renderHook(() => useDelegationMode()).result.current[0]).toBe('auto');
  });
});
