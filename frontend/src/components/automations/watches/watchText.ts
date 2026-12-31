// Le parole della scheda «Avvisi».
import type { Watch, WatchStatus } from '../../../api/watches';
import { relativeTime } from '../../../utils/relativeTime';

export const STATUS_LABELS: Record<WatchStatus, string> = { active: 'Attivo', paused: 'In pausa', halted: 'Fermato', expired: 'Scaduto' };

const SIZES: Array<[number, string, string]> = [
  [1440, 'giorno', 'giorni'],
  [60, 'ora', 'ore'],
  [1, 'minuto', 'minuti'],
];

/** «ogni 8 ore». */
export function everyText(minutes: number): string {
  const [size, one, many] = SIZES.find(([s]) => minutes % s === 0) ?? SIZES[2];
  const count = minutes / size;
  return count === 1 ? `ogni ${one}` : `ogni ${count} ${many}`;
}

const CHOICES = [5, 15, 30, 60, 180, 240, 360, 480, 720, 1440, 4320, 10080];

/** Le frequenze che la fonte ammette, con quella di adesso. */
export function everyChoices({ every_minutes, min_minutes }: Pick<Watch, 'every_minutes' | 'min_minutes'>): number[] {
  return [...new Set([...CHOICES.filter((m) => m >= min_minutes), every_minutes])].sort((a, b) => a - b);
}

const OUTCOMES: Record<string, string> = {
  created: 'appena creato',
  found: 'ha trovato qualcosa',
  nothing: 'niente di nuovo',
  failed: 'non riuscito, riprovo',
  waiting_model: 'ci sono risultati da valutare: aspetto il modello locale',
  capped: 'ci sono novità, ma per oggi ho già scritto abbastanza: arrivano domani',
  quiet: 'ci sono novità, che aspettano la fine delle ore di silenzio',
};

/** La riga in cima alla scheda; vuota se gli avvisi scrivono a qualsiasi ora. */
export function quietText(hours: string): string {
  const [from, to] = hours.split('-');
  return to ? `Dalle ${from} alle ${to} non ti scrivo: ciò che trovo arriva alla fine. Le allerte della protezione civile partono subito.` : '';
}

/** «3 ore fa, niente di nuovo». `null` se non ha ancora controllato. */
export function lastCheckText({ last_check_at, last_outcome }: Pick<Watch, 'last_check_at' | 'last_outcome'>, now?: Date): string | null {
  const when = last_check_at && relativeTime(last_check_at, now);
  return when ? [when, OUTCOMES[last_outcome]].filter(Boolean).join(', ') : null;
}

/** «tra 5 ore»; «a momenti» se l'ora è già passata. */
export function nextCheckText(iso: string, now: Date = new Date()): string {
  const minutes = Math.round((new Date(iso).getTime() - now.getTime()) / 60_000);
  if (!(minutes >= 1)) return 'a momenti';
  const format = new Intl.RelativeTimeFormat('it');
  if (minutes < 60) return format.format(minutes, 'minute');
  return minutes < 48 * 60 ? format.format(Math.round(minutes / 60), 'hour') : format.format(Math.round(minutes / 1440), 'day');
}

export const dayText = (iso: string) => new Date(iso).toLocaleDateString('it-IT', { day: 'numeric', month: 'long', year: 'numeric' });

const RENEW_DAYS = 14;

/** La scadenza è abbastanza vicina da proporre il rinnovo. */
export const expiresSoon = (iso: string, now: Date = new Date()) => new Date(iso).getTime() - now.getTime() < RENEW_DAYS * 86_400_000;
