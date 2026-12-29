import { useCallback, useRef, useState } from 'react';
import { sendStreamMessage, type ChatRequest, type QueuedEvent } from '../api/chat';
import { removeQueuedMessage, type QueuedItem } from '../api/threads';
import { formatApiError, sendErrorMessage } from '../utils/error';
import type { SendOptions } from './useChat';

/** Un messaggio in coda, come lo mostra la UI: `previews` sono le immagini appena allegate (dopo un reload c'è solo il numero). */
export interface QueuedMessage extends QueuedItem {
  previews?: string[];
  /** In incognito: l'`incognito_keep` con cui è partito, contando le risposte che dovevano ancora arrivare. */
  keep?: number;
}

export function toChatRequest(threadId: string, input: string, options: SendOptions, images?: string[]): ChatRequest {
  return {
    // Di un pulsante vanno solo gli id: il testo lo prende il server dal blocco salvato
    ...(options.uiChoice ? { ui_choice: options.uiChoice } : { input }),
    thread_id: threadId,
    force_mode: options.mode,
    execute: options.execute,
    reasoning_effort: options.reasoningEffort,
    provider: options.provider,
    model: options.model,
    incognito: options.incognito,
    isolated: options.isolated,
    clean: options.clean,
    incognito_keep: options.incognitoKeep,
    web_search: options.webSearch,
    images,
    security_mode: options.securityMode,
    delegation: options.delegation,
    sensitivity: options.sensitivity,
  };
}

/**
 * Coda dei messaggi mandati mentre un turno lavora (T0). Il backend li tiene in memoria e li salva nella conversazione
 * solo quando il loro turno parte: fino ad allora la UI li mostra a parte, dopo i messaggi.
 */
export function useTurnQueue(currentThreadId: string | null, onError: (threadId: string, message: string) => void) {
  const [queueMap, setQueueMap] = useState<Record<string, QueuedMessage[]>>({});

  const setQueue = useCallback((threadId: string, items: QueuedItem[] | undefined) => {
    setQueueMap((prev) => ({ ...prev, [threadId]: items ?? [] }));
  }, []);

  /** Mette in coda, nella UI, il messaggio che il backend ha accodato (evento `queued` di un invio). */
  const addQueued = useCallback((threadId: string, event: QueuedEvent, input: string, images?: string[], keep?: number) => {
    const item: QueuedMessage = {
      queue_id: event.queue_id,
      task: input,
      created_at: new Date().toISOString(),
      images: images?.length ?? 0,
      previews: images?.length ? images : undefined,
      keep,
    };
    setQueueMap((prev) => ({ ...prev, [threadId]: [...(prev[threadId] ?? []), item] }));
  }, []);

  /** Manda il messaggio mentre il thread è occupato. Restituisce false se il backend l'ha invece avviato subito. */
  const submit = useCallback(async (threadId: string, input: string, options: SendOptions) => {
    const images = options.images?.length ? options.images : undefined;
    let queued = false;
    // Se il primo evento non è `queued` il turno è partito subito (l'altro era appena finito): si smette di leggere
    const controller = new AbortController();
    try {
      await sendStreamMessage(toChatRequest(threadId, input, options, images), {
        onEvent: (type) => {
          if (type !== 'queued') controller.abort();
        },
        onQueued: (event) => {
          queued = true;
          addQueued(threadId, event, input, images, options.incognitoKeep);
        },
      }, controller.signal);
    } catch (err) {
      onError(threadId, `Errore dell'API: ${sendErrorMessage(err, 'Messaggio non messo in coda')}`);
      return true;
    }
    return queued;
  }, [onError, addQueued]);

  const remove = useCallback(
    async (queueId: string) => {
      if (!currentThreadId) return;
      try {
        await removeQueuedMessage(currentThreadId, queueId);
      } catch (err) {
        onError(currentThreadId, formatApiError(err, 'Messaggio non tolto dalla coda'));
        return;
      }
      setQueueMap((prev) => ({ ...prev, [currentThreadId]: (prev[currentThreadId] ?? []).filter((q) => q.queue_id !== queueId) }));
    },
    [currentThreadId, onError]
  );

  const queueRef = useRef(queueMap);
  queueRef.current = queueMap;
  /** La coda di una conversazione, anche non aperta. */
  const queuedOf = useCallback((threadId: string) => queueRef.current[threadId] ?? [], []);

  const queued = currentThreadId ? queueMap[currentThreadId] ?? [] : [];
  return { queued, setQueue, addQueued, submit, remove, queuedOf };
}
