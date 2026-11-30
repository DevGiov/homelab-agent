import { useCallback, useEffect, useState } from 'react';
import { listTasks, type TaskSummary } from '../api/tasks';

const POLL_MS = 5000;

/**
 * Task attivi per il contatore dell'intestazione: si leggono all'apertura della vista e al ritorno del focus, poi ogni
 * 5 s finché ce n'è almeno uno. `refreshKey` cambia quando la chat ha un task nuovo (un turno appena diventato task). Con il pannello aperto si legge anche l'elenco completo (attivi e finiti di recente).
 */
export function useActiveTasks(panelOpen: boolean, refreshKey: unknown = null) {
  const [active, setActive] = useState<TaskSummary[]>([]);
  const [all, setAll] = useState<TaskSummary[]>([]);

  const refresh = useCallback(async () => {
    try {
      setActive(await listTasks({ status: 'active' }));
      if (panelOpen) setAll(await listTasks({ status: 'all' }));
    } catch {
      // Backend irraggiungibile o task spenti: il contatore resta com'è
    }
  }, [panelOpen]);

  useEffect(() => {
    void refresh();
    window.addEventListener('focus', refresh);
    return () => window.removeEventListener('focus', refresh);
  }, [refresh, refreshKey]);

  const hasActive = active.length > 0;
  useEffect(() => {
    if (!hasActive && !panelOpen) return;
    // Un pannello aperto su soli task finiti non ha niente da seguire: basta la lettura all'apertura
    if (!hasActive) return;
    const timer = setInterval(() => void refresh(), POLL_MS);
    return () => clearInterval(timer);
  }, [hasActive, panelOpen, refresh]);

  return { active, all: panelOpen ? all : [], refresh };
}
