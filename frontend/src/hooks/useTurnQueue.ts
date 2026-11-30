import { useCallback, useState } from 'react';
import { sendStreamMessage, type ChatRequest } from '../api/chat';
import { removeQueuedMessage, type QueuedItem } from '../api/threads';
import { formatApiError } from '../utils/error';
import type { SendOptions } from './useChat';

/** Un messaggio in coda, come lo mostra la UI: `previews` sono le immagini appena allegate (dopo un reload c'è solo il numero). */
export interface QueuedMessage extends QueuedItem {
  previews?: string[];
}

export function toChatRequest(threadId: string, input: string, options: SendOptions, images?: string[]): ChatRequest {
  return {
    input,
    thread_id: threadId,
    force_mode: options.mode,
    execute: options.execute,
    reasoning_budget: options.reasoningBudget,
    provider: options.provider,
    model: options.model,
    incognito: options.incognito,
    web_search: options.webSearch,
    images,
    security_mode: options.securityMode,
    sensitivity: options.sensitivity,
  };
}

/**
 * Coda dei messaggi mandati mentre un turno lavora (T0). Il backend li tiene in memoria e li salva nella conversazione
 * solo quando il loro turno parte: fino ad allora la UI li mostra a parte, dopo i messaggi.
 */
export function useTurnQueue(currentThreadId: string | null, onError: (message: string) => void) {
  const [queueMap, setQueueMap] = useState<Record<string, QueuedMessage[]>>({});

  const setQueue = useCallback((threadId: string, items: QueuedItem[] | undefined) => {
    setQueueMap((prev) => ({ ...prev, [threadId]: items ?? [] }));
  }, []);

  /** Manda il messaggio mentre il thread è occupato. Restituisce false se il backend l'ha invece avviato subito. */
  const submit = useCallback(async (threadId: string, input: string, options: SendOptions) => {
    const images = options.images?.length ? options.images : undefined;
    let queued = false;
    // Se il primo evento non è `queued` il turno è partito subito (l'altro era appena finito): si smette di leggere
    const controller = new AbortController();
    const bail = () => {
      if (!queued) controller.abort();
    };
    try {
      await sendStreamMessage(toChatRequest(threadId, input, options, images), {
        onSync: bail,
        onReasoning: bail,
        onContent: bail,
        onMetrics: bail,
        onFallback: bail,
        onRetrieval: bail,
        onFinal: bail,
        onQueued: (event) => {
          queued = true;
          const item: QueuedMessage = {
            queue_id: event.queue_id,
            task: input,
            created_at: new Date().toISOString(),
            images: images?.length ?? 0,
            previews: images,
          };
          setQueueMap((prev) => ({ ...prev, [threadId]: [...(prev[threadId] ?? []), item] }));
        },
      }, controller.signal);
    } catch (err) {
      onError(`Errore dell'API: ${formatApiError(err, 'Messaggio non messo in coda')}`);
      return true;
    }
    return queued;
  }, [onError]);

  const remove = useCallback(
    async (queueId: string) => {
      if (!currentThreadId) return;
      try {
        await removeQueuedMessage(currentThreadId, queueId);
      } catch (err) {
        onError(formatApiError(err, 'Messaggio non tolto dalla coda'));
        return;
      }
      setQueueMap((prev) => ({ ...prev, [currentThreadId]: (prev[currentThreadId] ?? []).filter((q) => q.queue_id !== queueId) }));
    },
    [currentThreadId, onError]
  );

  const queued = currentThreadId ? queueMap[currentThreadId] ?? [] : [];
  return { queued, setQueue, submit, remove };
}
