import { useCallback, useEffect, useRef, useState } from 'react';
import { ApiError } from '../api/http';
import { getTask, isActiveTask, streamTask, type TaskDetails, type TaskSummary, type TaskStatus, type TaskStreamEvent } from '../api/tasks';

const POLL_MS = 3000;

/** I campi di un passo che lo stream porta oltre al riassunto: anteprime, durata, nota (W17, ISS-64) e numero di immagini. */
const stepData = (event: TaskStreamEvent, phase: 'start' | 'end') => ({
  phase,
  index: event.index,
  tool: event.tool,
  summary: event.summary,
  ok: event.ok,
  ...(event.note ? { note: event.note } : {}),
  ...(event.args_preview ? { args_preview: event.args_preview } : {}),
  ...(event.result_preview ? { result_preview: event.result_preview } : {}),
  ...(typeof event.duration_ms === 'number' ? { duration_ms: event.duration_ms } : {}),
  ...(event.images ? { images: event.images } : {}),
});

/** Applica un evento `step` al task; `null` se l'evento non cambia nulla che si veda sulla scheda. */
function applyStep(task: TaskDetails, event: TaskStreamEvent): TaskDetails | null {
  if (event.type !== 'step') return null;
  const events = task.events ?? [];
  // Lo stesso passo non conta due volte: il dettaglio riletto lo ha già, o lo stream lo ripete
  const has = (phase: string) =>
    event.index != null && events.some((e) => e.type === 'step' && e.data?.phase === phase && e.data?.index === event.index && e.data?.tool === event.tool && e.data?.summary === event.summary);
  if (event.phase === 'start') {
    const next = has('start') ? events : [...events, { ts: new Date().toISOString(), type: 'step', data: stepData(event, 'start') }];
    return { ...task, current_step: event.summary ?? null, events: next };
  }
  if (event.phase === 'end') {
    // L'elenco "Mostra i passi" segue lo stream: il passo chiuso entra in `events`
    if (has('end')) return { ...task, current_step: null };
    const entry = { ts: new Date().toISOString(), type: 'step', data: stepData(event, 'end') };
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
  // L'ultima nota di avanzamento del modello, finché non arriva il passo che la porta (W17)
  const [liveNote, setLiveNote] = useState<string | null>(null);
  // Il backend non conosce il task (404): la pagina del task lo dice
  const [missing, setMissing] = useState(false);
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

  // Quanti eventi dello stream sono stati applicati: una lettura partita prima di uno di loro può non averlo, e non deve
  // cancellarlo (il backend salva un passo prima di annunciarlo: una lettura fatta dopo lo ha)
  const applied = useRef(0);

  const refresh = useCallback(async () => {
    try {
      for (let attempt = 0; attempt < 3; attempt++) {
        const before = applied.current;
        const next = await getTask(taskId);
        if (before !== applied.current && attempt < 2) continue;
        accept(next);
        return;
      }
    } catch (err) {
      if (err instanceof ApiError && err.status === 404) setMissing(true);
      // Altrimenti il backend è irraggiungibile: resta l'ultimo stato noto, il polling riprova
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
        // Stato, fine e task non in esecuzione: si rilegge il dettaglio, che porta anche gli eventi. Anche allo `sync`
        // (la prima volta e a ogni riaggancio): è il registro salvato, non lo snapshot, a dire cosa è già successo
        if (event.type === 'final' || event.type === 'status' || event.type === 'task' || event.type === 'sync') {
          if (event.type === 'sync') setLiveNote(event.progress_note ?? null);
          void refresh();
          return;
        }
        if (event.type === 'progress') {
          setLiveNote(event.text ?? null);
          return;
        }
        if (event.type === 'step' && latest.current) applied.current += 1;
        if (event.type === 'step' && event.phase === 'end') setLiveNote(null);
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

  return { task, status, refresh, merge, missing, liveNote: active ? liveNote : null };
}
