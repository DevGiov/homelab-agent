// Le route `/v1/guest` (docs/users/U3_GUEST_CONTRACT.md, U4_ROLES_CONTRACT.md e U5_TELEGRAM_CONTRACT.md): tutto ciò che la pagina di un utente
// che non è l'amministratore può chiamare, con `logout`.
import { http, postStream } from './http';
import { readSseEvents } from './sse';
import type { ToolAccess } from './roles';
import type { RequestStatus } from './userRequests';

export interface GuestStatus {
  name: string;
  /** Vuoto se l'assistente non ha un nome. */
  assistant_name: string;
  turns_left: number;
  turns_per_day: number;
  expires_at: string | null;
  busy: boolean;
  role_label: string;
  max_input_chars: number;
  /** 0: la conversazione non si salva. */
  keep_days: number;
  tools: Array<{ title: string; access: ToolAccess }>;
  /** Manca su un server precedente. */
  telegram?: GuestTelegramStatus;
}

export interface GuestTelegramStatus {
  /** Il ruolo permette di collegarlo. */
  allowed: boolean;
  linked: boolean;
  /** Il bot è acceso. */
  available: boolean;
}

/** Un codice per collegare Telegram: vale una volta sola, e uno nuovo annulla quello di prima. */
export interface TelegramCode {
  code: string;
  /** `null` se il nome del bot non si legge: resta il testo da mandare. */
  link: string | null;
  expires_at: string;
}

/** Vale finché il server non ha detto il limite del ruolo. */
export const GUEST_MAX_CHARS = 2000;

export type GuestEvent =
  | { type: 'chat'; id: string }
  | { type: 'content'; delta: string }
  | { type: 'content_reset' }
  | { type: 'step'; tool: string; title: string }
  | { type: 'final'; response: { response: string } }
  | { type: 'error'; error: string };

export interface GuestChat {
  id: string;
  title: string;
  updated_at: string;
}

export interface GuestChatMessage {
  from: 'user' | 'assistant';
  text: string;
  at: string;
}

export interface GuestRequest {
  id: string;
  question: string;
  status: RequestStatus;
  outcome: string | null;
  created_at: string;
}

export const getGuest = () => http.get<GuestStatus>('/guest');
export const stopGuest = () => http.post('/guest/stop');
/** Dimentica la conversazione in memoria; quelle salvate restano. */
export const forgetGuestChat = () => http.delete('/guest/chat');
export const listGuestChats = () => http.get<{ chats: GuestChat[] }>('/guest/chats').then((r) => r.chats);
export const getGuestChat = (id: string) =>
  http.get<{ id: string; title: string; messages: GuestChatMessage[] }>(`/guest/chats/${encodeURIComponent(id)}`);
export const deleteGuestChat = (id: string) => http.delete(`/guest/chats/${encodeURIComponent(id)}`);
export const createTelegramCode = () => http.post<TelegramCode>('/guest/telegram');
export const unlinkTelegram = () => http.delete('/guest/telegram');
export const listGuestRequests = () => http.get<{ requests: GuestRequest[] }>('/guest/requests').then((r) => r.requests);

export interface GuestTurn {
  /** La pagina non mostra niente prima di questo messaggio (è stata ricaricata): il server dimentica il resto. */
  first: boolean;
  /**
   * Solo per un ruolo che conserva: la conversazione salvata da continuare, `null` per cominciarne una. Senza, il campo
   * non si manda (il server lo rifiuta).
   */
  chat?: string | null;
}

/** Un turno. Un rifiuto prima di partire (occupato, quota) è un `ApiError`. */
export async function sendGuestMessage(
  text: string,
  { first, chat }: GuestTurn,
  onEvent: (event: GuestEvent) => void,
  signal: AbortSignal,
): Promise<void> {
  const res = await postStream('/guest/message', { text, ...(first && { keep: 0 }), ...(chat !== undefined && { chat }) }, signal);
  if (!res.body) return;
  for await (const event of readSseEvents(res.body)) onEvent(event as GuestEvent);
}
