// L'elenco delle CLI e lo stato del runner (`GET /v1/executors`), condiviso: righe dei task, piano, moduli e impostazioni
// leggono la stessa risposta. Vive finché qualcuno la usa: senza lettori si scarta, e la volta dopo si rilegge.
import { useCallback, useSyncExternalStore } from 'react';
import { getExecutors, type ExecutorsInfo } from '../api/executors';

let info: ExecutorsInfo | null = null;
let pending: Promise<void> | null = null;
let generation = 0;
const listeners = new Set<() => void>();

function load(): void {
  const mine = ++generation;
  pending = getExecutors()
    .then((value) => {
      if (mine !== generation) return;
      info = value;
      listeners.forEach((listener) => listener());
    })
    // Senza risposta resta quello che c'è: i nomi ricadono sull'id e i pulsanti dei lavori non compaiono
    .catch(() => {})
    .finally(() => {
      if (mine === generation) pending = null;
    });
}

/** Rilegge per chi è già in ascolto (dopo un cambio delle impostazioni). */
export function refreshExecutors(): void {
  if (listeners.size > 0) load();
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  // Più lettori montati insieme fanno una richiesta sola
  if (!pending) load();
  return () => {
    listeners.delete(listener);
    if (listeners.size > 0) return;
    info = null;
    pending = null;
    generation++;
  };
}

const snapshot = () => info;

export const useExecutors = (): ExecutorsInfo | null => useSyncExternalStore(subscribe, snapshot);

/** Il nome di una CLI per l'utente; una che il runner non ha più resta con il suo id. */
export function useCliName(): (cli: string | null | undefined) => string {
  const executors = useExecutors();
  return useCallback((cli) => (cli ? executors?.clis?.find((c) => c.id === cli)?.name ?? cli : ''), [executors]);
}
