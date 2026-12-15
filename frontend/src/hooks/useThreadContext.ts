import { useCallback, useEffect, useRef, useState } from 'react';
import {
  compactThread,
  getThreadContext,
  newChatFromSummary,
  resetThreadSummary,
  saveThreadSummary,
  type ThreadContext,
} from '../api/threadContext';
import { formatApiError } from '../utils/error';
import type { Notify } from './useFeedback';

export interface ThreadContextState {
  /** Lo stato del contesto della conversazione aperta (riassunto, note di ripiegamento); null finché non arriva. */
  context: ThreadContext | null;
  /** Un'azione è in corso: le altre aspettano. */
  busy: boolean;
  refresh: () => Promise<void>;
  /** "Compatta ora". `true` se il riassunto è cambiato. */
  compact: () => Promise<boolean>;
  saveSummary: (text: string) => Promise<boolean>;
  resetSummary: () => Promise<boolean>;
  /** Crea la conversazione dal riassunto e ne dà l'id (e il titolo); null se non è riuscito. */
  newChat: () => Promise<{ threadId: string; title: string } | null>;
}

interface Options {
  /** Un turno è in corso: a fine turno lo stato si rilegge (il ripiegamento automatico può aver aggiunto una nota). */
  isLoading: boolean;
  /** Incognito: nessun riassunto, nessuna lettura, le azioni non partono. */
  incognito: boolean;
  notify: Notify;
}

/**
 * Il contesto della conversazione aperta (W23): lo stato del riassunto e le note di ripiegamento, riletti all'apertura e a
 * ogni fine di turno, e le azioni "Compatta ora", modifica e azzeramento del riepilogo, nuova chat dal riepilogo.
 */
export function useThreadContext(threadId: string | null, { isLoading, incognito, notify }: Options): ThreadContextState {
  const [loaded, setLoaded] = useState<ThreadContext | null>(null);
  const [busy, setBusy] = useState(false);
  const current = useRef(threadId);
  current.current = threadId;
  // Lo stato vale per la conversazione per cui è stato letto: passando a un'altra non resta quello vecchio
  const context = loaded && loaded.thread_id === threadId ? loaded : null;

  const refresh = useCallback(async () => {
    if (!threadId || incognito) return;
    try {
      const fresh = await getThreadContext(threadId);
      if (current.current === threadId) setLoaded(fresh);
    } catch (err) {
      // Una conversazione nuova o un backend che non risponde: il misuratore resta com'è, nessun errore in chat
      console.warn('Contesto della conversazione non letto:', err);
    }
  }, [threadId, incognito]);

  // All'apertura e a ogni fine di turno
  useEffect(() => {
    if (!isLoading) void refresh();
  }, [refresh, isLoading]);

  const act = useCallback(
    async <T,>(work: () => Promise<T>, onDone: (result: T) => string | null): Promise<T | null> => {
      if (!threadId) return null;
      if (incognito) {
        notify('error', 'In incognito la conversazione non ha un riepilogo.');
        return null;
      }
      setBusy(true);
      try {
        const result = await work();
        const message = onDone(result);
        if (message) notify('success', message);
        return result;
      } catch (err) {
        notify('error', formatApiError(err));
        return null;
      } finally {
        setBusy(false);
      }
    },
    [threadId, incognito, notify],
  );

  const compact = useCallback(async () => {
    const result = await act(
      () => compactThread(threadId as string),
      (r) => (r.compacted ? `Conversazione compattata: ${r.folded} messaggi nel riepilogo.` : 'Niente da compattare: i messaggi sono già pochi.'),
    );
    if (!result) return false;
    setLoaded(result.context);
    return result.compacted;
  }, [act, threadId]);

  const saveSummary = useCallback(
    async (text: string) => {
      const result = await act(() => saveThreadSummary(threadId as string, text), () => 'Riepilogo salvato.');
      if (result) setLoaded(result);
      return result !== null;
    },
    [act, threadId],
  );

  const resetSummary = useCallback(async () => {
    const result = await act(
      () => resetThreadSummary(threadId as string),
      () => 'Riepilogo azzerato: i messaggi tornano nella finestra.',
    );
    if (result) setLoaded(result);
    return result !== null;
  }, [act, threadId]);

  const newChat = useCallback(async () => {
    const result = await act(() => newChatFromSummary(threadId as string), () => 'Nuova conversazione dal riepilogo.');
    return result ? { threadId: result.thread_id, title: result.title } : null;
  }, [act, threadId]);

  return { context, busy, refresh, compact, saveSummary, resetSummary, newChat };
}
