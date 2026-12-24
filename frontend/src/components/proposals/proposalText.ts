import { longDate } from '../../utils/calendarDates';

const DAY_MS = 86_400_000;
/** La scadenza si dice solo quando manca meno di questo. */
const EXPIRY_WARNING_MS = 7 * DAY_MS;

/** La data di una proposta (`AAAA-MM-GG` o `AAAA-MM-GGTHH:MM`, ora di Roma): così com'è scritta, senza cambi di fuso. */
export function proposalDate(date: string): string {
  const [day, time] = date.split('T');
  return time ? `${longDate(day)} alle ${time.slice(0, 5)}` : longDate(day);
}

/** Quando è successo un istante del server, nell'ora di chi guarda. Vuoto se non si legge. */
export function whenText(iso: string): string {
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return '';
  return at.toLocaleString('it-IT', { weekday: 'long', day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit' });
}

export function expiryText(expiresAt: string | null, now: Date = new Date()): string | null {
  if (!expiresAt) return null;
  const left = new Date(expiresAt).getTime() - now.getTime();
  if (Number.isNaN(left) || left >= EXPIRY_WARNING_MS) return null;
  if (left <= 0) return 'Sta per essere cancellata';
  if (left < DAY_MS) return 'Si cancella entro 24 ore';
  const days = Math.floor(left / DAY_MS);
  return `Si cancella tra ${days} ${days === 1 ? 'giorno' : 'giorni'}`;
}

export const repeatedText = (times: number) => (times === 1 ? 'Tornata un’altra volta' : `Tornata altre ${times} volte`);
