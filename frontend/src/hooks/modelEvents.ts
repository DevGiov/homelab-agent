import { apiUrl } from '../api/http';

/** Cambio di stato di un modello, come lo manda `GET /v1/models/events` (gli eventi di llama-swap). */
export interface ModelStatusEvent {
  model: string;
  status: string;
}

interface Subscriber {
  onEvent: (event: ModelStatusEvent) => void;
  /** Il canale si è chiuso dopo troppi errori: da qui in poi serve il polling. */
  onGivenUp: () => void;
}

interface Channel {
  source: EventSource;
  subscribers: Set<Subscriber>;
  errors: number;
  givenUp: boolean;
}

/** Errori di fila dopo cui si smette di riconnettersi: un provider che non è llama.cpp chiude lo stream a ogni tentativo. */
export const MAX_EVENT_ERRORS = 3;

const channels = new Map<string, Channel>();

/**
 * Ascolta i cambi di stato dei modelli di un provider llama.cpp. Il canale (un `EventSource`) è uno solo per provider ed è
 * condiviso da chi si iscrive: si apre alla prima iscrizione e si chiude all'ultima. Dopo `MAX_EVENT_ERRORS` errori si chiude
 * e chi ascolta riceve `onGivenUp`, per ripiegare sul polling. Restituisce la funzione che toglie l'iscrizione.
 */
export function subscribeModelEvents(provider: string, onEvent: Subscriber['onEvent'], onGivenUp: Subscriber['onGivenUp']): () => void {
  const subscriber: Subscriber = { onEvent, onGivenUp };
  let channel = channels.get(provider);
  if (!channel) {
    if (typeof EventSource === 'undefined') {
      onGivenUp();
      return () => {};
    }
    const created: Channel = { source: new EventSource(apiUrl('/models/events', { provider })), subscribers: new Set(), errors: 0, givenUp: false };
    created.source.onmessage = (message) => {
      created.errors = 0;
      let event: ModelStatusEvent;
      try {
        event = JSON.parse(message.data);
      } catch {
        return;
      }
      if (typeof event?.model !== 'string') return;
      for (const s of created.subscribers) s.onEvent(event);
    };
    created.source.onerror = () => {
      created.errors += 1;
      if (created.errors < MAX_EVENT_ERRORS || created.givenUp) return;
      created.givenUp = true;
      created.source.close();
      for (const s of created.subscribers) s.onGivenUp();
    };
    channels.set(provider, created);
    channel = created;
  }
  channel.subscribers.add(subscriber);
  if (channel.givenUp) onGivenUp();

  const current = channel;
  return () => {
    current.subscribers.delete(subscriber);
    if (current.subscribers.size === 0) {
      current.source.close();
      if (channels.get(provider) === current) channels.delete(provider);
    }
  };
}
