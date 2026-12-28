import { useEffect, useState, useSyncExternalStore } from 'react';
import type { DelegationMode } from '../api/chat';
import { getSection, type TaskSettings } from '../api/settings';

const STORAGE_KEY = 'homelab_delegation_mode';
const MODES: readonly DelegationMode[] = ['auto', 'always', 'never'];
const listeners = new Set<() => void>();

/** La scelta fatta nella chat, o null: vale il predefinito della Web UI nelle impostazioni dei task. */
const read = (): DelegationMode | null => {
  try {
    const saved = localStorage.getItem(STORAGE_KEY) as DelegationMode | null;
    return saved && MODES.includes(saved) ? saved : null;
  } catch {
    return null;
  }
};

const subscribe = (listener: () => void) => {
  listeners.add(listener);
  return () => listeners.delete(listener);
};

/** Una scelta uguale al predefinito (o null) toglie la scelta: la chat torna a seguire le impostazioni. */
export function setDelegationMode(mode: DelegationMode | null) {
  try {
    if (mode === null) localStorage.removeItem(STORAGE_KEY);
    else localStorage.setItem(STORAGE_KEY, mode);
  } catch {
    // La scelta vale per questa pagina
  }
  listeners.forEach((listener) => listener());
}

/** Il predefinito della Web UI (`tasks.delegation_web`), letto una volta per pagina; 'auto' finché non arriva. */
let webDefault: DelegationMode = 'auto';
let loaded: Promise<void> | null = null;
const loadWebDefault = () => {
  loaded ??= getSection<TaskSettings>('tasks')
    .then((s) => {
      const value = s?.delegation_web?.value;
      if (value && MODES.includes(value)) webDefault = value;
    })
    .catch(() => {
      // Impostazioni non leggibili: si mostra 'auto' e non si manda niente, decide il backend. La prossima volta si
      // riprova (la prima lettura può essere quella di prima del login)
      loaded = null;
    });
  return loaded;
};

/**
 * "In background" (W16). Restituisce il valore mostrato (la scelta della chat o il predefinito della Web UI), il valore
 * da mandare (solo una scelta diversa dal predefinito; undefined = decide il predefinito del backend) e il setter.
 * La scelta resta in localStorage come la modalità di sicurezza.
 */
export function useDelegationMode(): [DelegationMode, DelegationMode | undefined, (mode: DelegationMode) => void] {
  const chosen = useSyncExternalStore(subscribe, read);
  const [fallback, setFallback] = useState<DelegationMode>(webDefault);
  useEffect(() => {
    let alive = true;
    void loadWebDefault().then(() => alive && setFallback(webDefault));
    return () => {
      alive = false;
    };
  }, []);
  const set = (mode: DelegationMode) => setDelegationMode(mode === fallback ? null : mode);
  return [chosen ?? fallback, chosen ?? undefined, set];
}

/** Solo per i test: dimentica il predefinito letto. */
export function resetDelegationDefaultForTests() {
  webDefault = 'auto';
  loaded = null;
}
