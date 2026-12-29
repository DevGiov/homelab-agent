// Le route `/v1/guest` (docs/users/U3_GUEST_CONTRACT.md): tutto ciò che la pagina di un ospite può chiamare, con `logout`.
import { http, postStream } from './http';
import { readSseEvents } from './sse';

export interface GuestStatus {
  name: string;
  /** Vuoto se l'assistente non ha un nome. */
  assistant_name: string;
  turns_left: number;
  turns_per_day: number;
  expires_at: string | null;
  busy: boolean;
}

export const GUEST_MAX_CHARS = 2000;

export type GuestEvent =
  | { type: 'content'; delta: string }
  | { type: 'content_reset' }
  | { type: 'step'; tool: string }
  | { type: 'final'; response: { response: string } }
  | { type: 'error'; error: string };

export const getGuest = () => http.get<GuestStatus>('/guest');
export const stopGuest = () => http.post('/guest/stop');
export const forgetGuestChat = () => http.delete('/guest/chat');

/** Un turno. Un rifiuto prima di partire (occupato, quota) è un `ApiError`. */
/** `first`: la pagina non mostra niente prima di questo messaggio (è stata ricaricata), quindi il server dimentica il resto. */
export async function sendGuestMessage(text: string, first: boolean, onEvent: (event: GuestEvent) => void, signal: AbortSignal): Promise<void> {
  const res = await postStream('/guest/message', first ? { text, keep: 0 } : { text }, signal);
  if (!res.body) return;
  for await (const event of readSseEvents(res.body)) onEvent(event as GuestEvent);
}
