// Gli avvisi (docs/automations/WATCHES_DESIGN.md): si creano in chat; qui si leggono, si fermano, se ne cambia il ritmo.
import { http } from './http';

export type WatchStatus = 'active' | 'paused' | 'halted' | 'expired';

export interface WatchFound {
  title: string;
  /** Vuoto se la fonte non dà un indirizzo che si può aprire. */
  url: string;
  site: string;
  value: number | null;
  /** «€», «USD»; vuota se la fonte non la dice. */
  currency: string;
  /** Il prezzo è in una valuta diversa da quella del limite, che quindi non è verificato. */
  other_currency: boolean;
  /** `null` per una voce che non si è saputa valutare. */
  told_at: string | null;
  /** C'era già alla prima risposta della sua fonte. */
  at_creation: boolean;
}

export interface Watch {
  id: string;
  what: string;
  /** La condizione in parole; vuota se conta ogni novità. */
  rule: string;
  /** Il campo del numero della condizione. */
  field: string;
  tool: string;
  args: Record<string, unknown>;
  status: WatchStatus;
  /** Perché si è fermato da solo. */
  reason: string;
  every_minutes: number;
  min_minutes: number;
  created_at: string;
  expires_at: string;
  next_check_at: string;
  last_check_at: string | null;
  /** `created`, `found`, `nothing`, `failed`, `waiting_model`, `capped`, `quiet`, `halted`, `expired`; il backend può aggiungerne. */
  last_outcome: string;
  last_detail: string;
  failures: number;
  unread: number;
  /** L'ultimo messaggio non è arrivato su Telegram. */
  undelivered: boolean;
  /** Voci trovate che aspettano il giudizio del modello. */
  waiting: number;
  found: WatchFound[];
  /** Voci di cui il modello non ha saputo dire se soddisfano la condizione. */
  unjudged: WatchFound[];
  /** L'ora in cui finiscono le ore di silenzio, se qualcosa la aspetta; altrimenti vuota. */
  held_until: string;
}

const BASE = '/automations/watches';
const path = (id: string) => `${BASE}/${encodeURIComponent(id)}`;

/** `running` false: lo scheduler delle automazioni è spento. `quiet_hours`: `HH:MM-HH:MM` in cui gli avvisi non scrivono, o vuota. */
export function listWatches(): Promise<{ watches: Watch[]; running: boolean; quiet_hours: string }> {
  return http.get(BASE);
}

export function countUnreadWatches(): Promise<{ unread: number }> {
  return http.get(`${BASE}/unread`);
}

export function markWatchesSeen(): Promise<void> {
  return http.post(`${BASE}/seen`);
}

export function checkWatchNow(id: string): Promise<Watch> {
  return http.post(`${path(id)}/check`);
}

export function changeWatch(id: string, changes: { status?: 'active' | 'paused'; every_minutes?: number; renew?: true }): Promise<Watch> {
  return http.patch(path(id), changes);
}

export function deleteWatch(id: string): Promise<void> {
  return http.delete(path(id));
}
