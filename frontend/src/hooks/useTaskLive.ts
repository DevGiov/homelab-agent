import { useCallback, useEffect, useRef, useState } from 'react';
import { getTask, isActiveTask, streamTask, type TaskDetails, type TaskSummary, type TaskStatus, type TaskStreamEvent } from '../api/tasks';

const POLL_MS = 3000;

/** Applica un evento `step` al task; `null` se l'evento non cambia nulla che si veda sulla scheda. */
function applyStep(task: TaskDetails, event: TaskStreamEvent): TaskDetails | null {
  if (event.type !== 'step') return null;
  if (event.phase === 'start') return { ...task, current_step: event.summary ?? null };
  if (event.phase === 'end') {
    // L'elenco "Mostra i passi" segue lo stream: il passo chiuso entra in `events`. Lo stesso indice non conta due volte (il
    // dettaglio riletto lo ha già, o lo stream lo ripete)
    const events = task.events ?? [];
    const seen = event.index != null && events.some((e) => e.type === 'step' && e.data?.phase === 'end' && e.data?.index === event.index);
    if (seen) return { ...task, current_step: null };
    const entry = { ts: new Date().toISOString(), type: 'step', data: { phase: 'end', index: event.index, tool: event.tool, summary: event.summary, ok: event.ok, note: event.note } };
    return { ...task, current_step: null, steps_done: task.steps_done + (event.ok ? 1 : 0), events: [...events, entry] };
  }
  return null;
}

/**
 * Stato vivo di un task: lo legge all'inizio, mentre è attivo segue lo stream e, se lo stream non c'è o si chiude,
 * interroga ogni 3 s. `onFinished` scatta solo se la scheda vede il passaggio da attivo a finale: un task già finito
 * quando la scheda compare (anche dopo che la cronologia è stata riletta) non lo fa scattare. `onNeedsInput` scatta quando
 * il task passa a `input_required`: il messaggio con la richiesta di approvazione è nella cronologia, che la conversazione
 * rilegge per mostrarlo (W18).
 */
export function useTaskLive(
  taskId: string,
  initialStatus: TaskStatus,
  onFinished?: (task: TaskDetails) => void,
  onNeedsInput?: (task: TaskDetails) => void
) {
  const [task, setTask] = useState<TaskDetails | null>(null);
  const [streaming, setStreaming] = useState(false);
  const status: TaskStatus = task?.status ?? initialStatus;
  const wasActive = useRef(isActiveTask(initialStatus));
  const finishedRef = useRef(onFinished);
  finishedRef.current = onFinished;
  const needsInputRef = useRef(onNeedsInput);
  needsInputRef.current = onNeedsInput;
  const lastStatus = useRef<TaskStatus>(initialStatus);

  const latest = useRef<TaskDetails | null>(null);

  const accept = useCallback((next: TaskDetails) => {
    latest.current = next;
    setTask(next);
    const active = isActiveTask(next.status);
    if (wasActive.current && !active) finishedRef.current?.(next);
    wasActive.current = active;
    if (next.status === 'input_required' && lastStatus.current !== 'input_required') needsInputRef.current?.(next);
    lastStatus.current = next.status;
  }, []);

  const refresh = useCallback(async () => {
    try {
      accept(await getTask(taskId));
    } catch {
      // Backend irraggiungibile: resta l'ultimo stato noto, il polling riprova
    }
  }, [taskId, accept]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const active = isActiveTask(status);

  // Stream finché il task è attivo
  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    setStreaming(true);
    streamTask(
      taskId,
      (event) => {
        // Stato, fine e task non in esecuzione: si rilegge il dettaglio, che porta anche gli eventi
        if (event.type === 'final' || event.type === 'status' || event.type === 'task') {
          void refresh();
          return;
        }
        setTask((prev) => {
          const next = prev ? applyStep(prev, event) : null;
          if (next) latest.current = next;
          return next ?? prev;
        });
      },
      controller.signal
    )
      .catch(() => {})
      .finally(() => {
        if (!controller.signal.aborted) setStreaming(false);
      });
    return () => controller.abort();
  }, [taskId, active, refresh]);

  // Ripiego: senza stream si interroga ogni 3 s
  useEffect(() => {
    if (!active || streaming) return;
    const timer = setInterval(() => void refresh(), POLL_MS);
    return () => clearInterval(timer);
  }, [active, streaming, refresh]);

  /** Un `TaskSummary` appena ricevuto (la risposta di un comando) sul dettaglio già noto. */
  const merge = useCallback((summary: TaskSummary) => accept({ ...latest.current, ...summary, events: latest.current?.events ?? [] }), [accept]);

  return { task, status, refresh, merge };
}
