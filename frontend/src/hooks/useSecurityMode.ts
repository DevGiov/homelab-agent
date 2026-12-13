import { useSyncExternalStore } from 'react';
import type { SecurityMode } from '../api/chat';

const STORAGE_KEY = 'homelab_security_mode';
const listeners = new Set<() => void>();

// Dal 13/12/2026 il predefinito è `auto` (docs/security/AUTO_MODE_DESIGN.md, decisione 4). Un `normal` salvato prima era
// quasi sempre il vecchio predefinito: una volta sola diventa `auto`; chi poi sceglie di nuovo `normal` lo tiene
const MIGRATED_KEY = 'homelab_security_mode_auto_default';

function migrateOnce() {
  try {
    if (localStorage.getItem(MIGRATED_KEY)) return;
    if (localStorage.getItem(STORAGE_KEY) === 'normal') localStorage.setItem(STORAGE_KEY, 'auto');
    localStorage.setItem(MIGRATED_KEY, '1');
  } catch {
    // localStorage non disponibile: vale il predefinito
  }
}

const read = (): SecurityMode => {
  migrateOnce();
  return (localStorage.getItem(STORAGE_KEY) as SecurityMode) || 'auto';
};

const subscribe = (listener: () => void) => {
  listeners.add(listener);
  return () => listeners.delete(listener);
};

export function setSecurityMode(mode: SecurityMode) {
  localStorage.setItem(STORAGE_KEY, mode);
  listeners.forEach((listener) => listener());
}

/** Modalità di sicurezza condivisa tra toolbar della chat e impostazioni, persistita in localStorage. */
export function useSecurityMode(): [SecurityMode, (mode: SecurityMode) => void] {
  return [useSyncExternalStore(subscribe, read), setSecurityMode];
}
