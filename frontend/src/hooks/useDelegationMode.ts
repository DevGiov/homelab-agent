import { useSyncExternalStore } from 'react';
import type { DelegationMode } from '../api/chat';

const STORAGE_KEY = 'homelab_delegation_mode';
const MODES: readonly DelegationMode[] = ['auto', 'always', 'never'];
const listeners = new Set<() => void>();

const read = (): DelegationMode => {
  try {
    const saved = localStorage.getItem(STORAGE_KEY) as DelegationMode | null;
    return saved && MODES.includes(saved) ? saved : 'auto';
  } catch {
    return 'auto';
  }
};

const subscribe = (listener: () => void) => {
  listeners.add(listener);
  return () => listeners.delete(listener);
};

export function setDelegationMode(mode: DelegationMode) {
  try {
    localStorage.setItem(STORAGE_KEY, mode);
  } catch {
    // La scelta vale per questa pagina
  }
  listeners.forEach((listener) => listener());
}

/** "In background" (W16): se il prossimo messaggio diventa un task. Persistita in localStorage come la modalità di sicurezza. */
export function useDelegationMode(): [DelegationMode, (mode: DelegationMode) => void] {
  return [useSyncExternalStore(subscribe, read), setDelegationMode];
}
