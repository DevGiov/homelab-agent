import { act, renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it } from 'vitest';
import { useSecurityMode } from './useSecurityMode';

beforeEach(() => localStorage.clear());

describe('useSecurityMode', () => {
  it('parte da "auto" e propaga la modifica a tutti i componenti montati', () => {
    const toolbar = renderHook(() => useSecurityMode());
    const settings = renderHook(() => useSecurityMode());
    expect(toolbar.result.current[0]).toBe('auto');

    act(() => settings.result.current[1]('safest'));

    expect(toolbar.result.current[0]).toBe('safest');
    expect(localStorage.getItem('homelab_security_mode')).toBe('safest');
  });

  it('una volta sola porta un "normal" salvato prima ad "auto"; una scelta successiva di "normal" resta', () => {
    localStorage.setItem('homelab_security_mode', 'normal');
    const first = renderHook(() => useSecurityMode());
    expect(first.result.current[0]).toBe('auto');

    act(() => first.result.current[1]('normal'));
    const again = renderHook(() => useSecurityMode());
    expect(again.result.current[0]).toBe('normal');
  });

  it('non tocca le altre modalità salvate', () => {
    localStorage.setItem('homelab_security_mode', 'safest');
    expect(renderHook(() => useSecurityMode()).result.current[0]).toBe('safest');
  });
});
