import { useState, useEffect, useCallback, useMemo, useRef } from 'react';
import { checkHealth } from '../api/system';
import {
  listThreads,
  deleteThread as deleteThreadApi,
  deleteAllThreads as deleteAllThreadsApi,
  type ThreadItem,
} from '../api/threads';

// Il titolo di una conversazione lo genera il modello dopo il `final`: lo si rilegge una seconda volta dopo questo tempo
const TITLE_REFRESH_MS = 6000;
const LOCAL_TITLE_CHARS = 60;

/** Voce locale di una conversazione appena nata, finché l'elenco del backend non la porta: il titolo è l'inizio del primo messaggio. */
function localThread(threadId: string, firstMessage?: string, active = true, incognito = false): ThreadItem {
  // Il testo di una conversazione in incognito non finisce nel titolo della scheda né nella cronologia del browser
  if (incognito) return { thread_id: threadId, title: 'Conversazione in incognito', last_message: null, checkpoint_count: 0, incognito };
  const text = (firstMessage ?? '').replace(/\s+/g, ' ').trim();
  const title = text.length > LOCAL_TITLE_CHARS ? `${text.slice(0, LOCAL_TITLE_CHARS - 1)}…` : text;
  return { thread_id: threadId, title: title || undefined, last_message: null, checkpoint_count: 0, is_active: active };
}

/** Elenco delle conversazioni e salute del backend. Quale conversazione è aperta lo dice la URL (useRoute). */
export function useThreads() {
  const [fetchedThreads, setFetchedThreads] = useState<ThreadItem[]>([]);
  // Vero dopo il primo elenco arrivato: prima non si sa quali conversazioni esistono
  const [hasLoadedThreads, setHasLoadedThreads] = useState(false);
  // Conversazioni nate in questa pagina, che l'elenco del backend può non contenere ancora: compaiono al primo invio
  const [created, setCreated] = useState<ThreadItem[]>([]);
  const threads = useMemo(
    () => [...created.filter((c) => !fetchedThreads.some((t) => t.thread_id === c.thread_id)), ...fetchedThreads],
    [created, fetchedThreads]
  );
  const [isLoadingThreads, setIsLoadingThreads] = useState<boolean>(false);
  const [isBackendHealthy, setIsBackendHealthy] = useState<boolean | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Check Backend Health
  const verifyHealth = useCallback(async () => {
    try {
      const res = await checkHealth();
      setIsBackendHealthy(res.status === 'ok');
    } catch {
      setIsBackendHealthy(false);
    }
  }, []);

  // Fetch threads list
  // `silent`: lettura in sottofondo (a fine turno), senza il giro del pulsante di aggiornamento né il banner d'errore
  const loadThreads = useCallback(async (silent = false) => {
    if (!silent) setIsLoadingThreads(true);
    try {
      setFetchedThreads(await listThreads());
      setHasLoadedThreads(true);
    } catch (err: any) {
      console.error('Failed to load threads:', err);
      if (!silent) setError("Impossibile raggiungere l'API dell'assistente: controlla che il backend sia in esecuzione.");
    } finally {
      if (!silent) setIsLoadingThreads(false);
    }
  }, []);

  // Un turno è finito: l'elenco si rilegge subito (anteprima, ordine, pallino) e di nuovo dopo qualche secondo (titolo generato)
  const titleTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const refreshAfterTurn = useCallback(() => {
    void loadThreads(true);
    if (titleTimer.current) clearTimeout(titleTimer.current);
    titleTimer.current = setTimeout(() => {
      titleTimer.current = null;
      void loadThreads(true);
    }, TITLE_REFRESH_MS);
  }, [loadThreads]);
  useEffect(() => () => {
    if (titleTimer.current) clearTimeout(titleTimer.current);
  }, []);

  useEffect(() => {
    verifyHealth();
    loadThreads();
    const interval = setInterval(verifyHealth, 15000);
    return () => clearInterval(interval);
  }, [verifyHealth, loadThreads]);

  /** Una conversazione appena creata da questa pagina esiste anche se l'elenco non la mostra ancora. */
  const registerThread = useCallback((threadId: string, firstMessage?: string, active = true, incognito = false) => {
    setCreated((prev) => (prev.some((t) => t.thread_id === threadId) ? prev : [localThread(threadId, firstMessage, active, incognito), ...prev]));
    setError(null);
  }, []);

  /** Toglie una conversazione nata in questa pagina e non salvata. */
  const forgetThread = useCallback((threadId: string) => {
    setCreated((prev) => prev.filter((t) => t.thread_id !== threadId));
  }, []);

  // Conversazioni che la cronologia ha detto di non avere, quando l'elenco non era ancora arrivato
  const [emptyThreads, setEmptyThreads] = useState<ReadonlySet<string>>(new Set());
  const markEmpty = useCallback((threadId: string) => {
    setEmptyThreads((prev) => (prev.has(threadId) ? prev : new Set(prev).add(threadId)));
  }, []);

  /** La conversazione è nell'elenco, o è nata in questa pagina. */
  const isKnownThread = (threadId: string) => threads.some((t) => t.thread_id === threadId);

  /**
   * Vero quando la conversazione non c'è: eliminata, un link a una che non è mai esistita, o un incognito ricaricato. Lo
   * dice l'elenco o, se non arriva, la cronologia vuota.
   */
  const isMissingThread = (threadId: string) =>
    !isKnownThread(threadId) && (hasLoadedThreads || emptyThreads.has(threadId));

  const deleteThread = useCallback(async (threadId: string) => {
    try {
      await deleteThreadApi(threadId);
      setFetchedThreads((prev) => prev.filter((t) => t.thread_id !== threadId));
      setCreated((prev) => prev.filter((t) => t.thread_id !== threadId));
    } catch (err: any) {
      console.error(`Failed to delete thread ${threadId}:`, err);
      setError(`Eliminazione della conversazione ${threadId} non riuscita`);
    }
  }, []);

  const deleteAllThreads = useCallback(async () => {
    try {
      await deleteAllThreadsApi();
      setFetchedThreads([]);
      setCreated([]);
    } catch (err: any) {
      console.error('Failed to clear threads:', err);
      setError('Eliminazione delle conversazioni non riuscita');
    }
  }, []);

  return {
    threads,
    isLoadingThreads,
    isBackendHealthy,
    error,
    setError,
    loadThreads,
    refreshAfterTurn,
    registerThread,
    forgetThread,
    isKnownThread,
    isMissingThread,
    markEmpty,
    deleteThread,
    deleteAllThreads,
  };
}
