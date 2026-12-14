// Calcoli di data per le viste del calendario (settimana da lunedì, date locali).
import type { CalendarEventItem } from '../api/calendar';

export const MONTH_NAMES = [
  'Gennaio', 'Febbraio', 'Marzo', 'Aprile', 'Maggio', 'Giugno',
  'Luglio', 'Agosto', 'Settembre', 'Ottobre', 'Novembre', 'Dicembre',
];
export const DAY_NAMES_SHORT = ['Lun', 'Mar', 'Mer', 'Gio', 'Ven', 'Sab', 'Dom'];
export const DEFAULT_CALENDAR_COLOR = '#3b82f6';

const pad = (n: number) => String(n).padStart(2, '0');

/** `YYYY-MM-DD` nel fuso locale (toISOString userebbe UTC e sbaglierebbe giorno vicino alla mezzanotte). */
export const toDateKey = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;

/** `YYYY-MM`, chiave dei gruppi mensili dell'agenda. */
export const toMonthKey = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}`;

export const monthStartFromKey = (key: string) => {
  const [y, m] = key.split('-').map(Number);
  return new Date(y, m - 1, 1);
};

/** Lunedì della settimana che contiene `date`. */
export function mondayOf(date: Date): Date {
  const monday = new Date(date.getFullYear(), date.getMonth(), date.getDate());
  monday.setDate(monday.getDate() - ((monday.getDay() + 6) % 7));
  return monday;
}

export function weekDays(date: Date): Date[] {
  const monday = mondayOf(date);
  return Array.from({ length: 7 }, (_, i) => new Date(monday.getFullYear(), monday.getMonth(), monday.getDate() + i));
}

/** Titolo dell'intervallo settimanale, es. "14 - 20 Settembre 2026". */
export function weekRangeTitle(date: Date): string {
  const days = weekDays(date);
  const [monday, sunday] = [days[0], days[6]];
  const start = `${monday.getDate()} ${MONTH_NAMES[monday.getMonth()]}`;
  const end = `${sunday.getDate()} ${MONTH_NAMES[sunday.getMonth()]} ${sunday.getFullYear()}`;
  if (monday.getFullYear() !== sunday.getFullYear()) return `${start} ${monday.getFullYear()} - ${end}`;
  if (monday.getMonth() !== sunday.getMonth()) return `${start} - ${end}`;
  return `${monday.getDate()} - ${end}`;
}

export interface MonthGridDay {
  dateStr: string;
  dayNumber: number;
  isCurrentMonth: boolean;
  isToday: boolean;
}

/** Celle della griglia mensile: dal lunedì prima dell'1 alla domenica dopo l'ultimo giorno. */
export function buildMonthGrid(date: Date): MonthGridDay[] {
  const year = date.getFullYear();
  const month = date.getMonth();
  const first = mondayOf(new Date(year, month, 1));
  const last = new Date(year, month + 1, 0);
  // round: con il cambio dell'ora legale la differenza tra due mezzanotti non è un multiplo esatto di 24 h
  const daySpan = Math.round((last.getTime() - first.getTime()) / 86_400_000) + 1;
  const cellCount = Math.ceil(daySpan / 7) * 7;
  const today = toDateKey(new Date());

  return Array.from({ length: cellCount }, (_, i) => {
    const day = new Date(first.getFullYear(), first.getMonth(), first.getDate() + i);
    const dateStr = toDateKey(day);
    return { dateStr, dayNumber: day.getDate(), isCurrentMonth: day.getMonth() === month, isToday: dateStr === today };
  });
}

/** Nome di un giorno per i lettori di schermo, col numero dei suoi eventi: "14 novembre, 2 eventi". */
export function dayLabel(dateStr: string, eventCount: number): string {
  const [, month, day] = dateStr.split('-').map(Number);
  const count = eventCount === 0 ? 'nessun evento' : eventCount === 1 ? '1 evento' : `${eventCount} eventi`;
  return `${day} ${MONTH_NAMES[month - 1].toLowerCase()}, ${count}`;
}

/** Data estesa in italiano per i titoli ("sabato 14 novembre 2026"), la stessa forma dell'"Oggi" dell'elenco. */
export function longDate(dateStr: string): string {
  const [year, month, day] = dateStr.split('-').map(Number);
  return new Date(year, month - 1, day).toLocaleDateString('it-IT', { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' });
}

/** Il giorno dopo (o prima, con `delta` negativo) di una `YYYY-MM-DD`. */
export function shiftDateKey(dateStr: string, delta: number): string {
  const [y, m, d] = dateStr.split('-').map(Number);
  return toDateKey(new Date(y, m - 1, d + delta));
}

/** Oltre questi giorni un evento si disegna comunque come questi: un errore di data non deve riempire il calendario. */
const MAX_SPAN_DAYS = 62;

export interface EventSpan {
  /** Primo giorno, `YYYY-MM-DD`. */
  start: string;
  /** Ultimo giorno in cui l'evento compare (compreso). */
  end: string;
  /** Giorni coperti, almeno 1. */
  days: number;
}

/**
 * I giorni in cui compare un evento. La fine di un evento "tutto il giorno" arriva come giorno dopo (`DTEND` di iCalendar è
 * esclusiva) o come ore 23:59 dello stesso giorno (quelli creati qui): una fine a mezzanotte in punto, o senza orario, non
 * conta come giorno dell'evento.
 */
export function eventSpan(ev: Pick<CalendarEventItem, 'dtstart' | 'dtend'>): EventSpan {
  const start = ev.dtstart.substring(0, 10);
  let end = (ev.dtend || ev.dtstart).substring(0, 10);
  if (end > start) {
    const time = (ev.dtend || '').substring(11);
    if (!time || /^00:00(:00)?(\.0+)?Z?$/.test(time)) end = shiftDateKey(end, -1);
  }
  if (end < start) end = start;
  let days = 1;
  for (let day = start; day < end && days < MAX_SPAN_DAYS; days++) day = shiftDateKey(day, 1);
  if (days === MAX_SPAN_DAYS) end = shiftDateKey(start, MAX_SPAN_DAYS - 1);
  return { start, end, days };
}

/** Gli eventi per giorno: un evento di più giorni compare in ognuno dei suoi. */
export function groupByDate(events: CalendarEventItem[]): Map<string, CalendarEventItem[]> {
  const map = new Map<string, CalendarEventItem[]>();
  for (const ev of events) {
    const { start, days } = eventSpan(ev);
    for (let i = 0, key = start; i < days; i++, key = shiftDateKey(key, 1)) {
      map.set(key, [...(map.get(key) ?? []), ev]);
    }
  }
  return map;
}

export interface AgendaMonth {
  monthKey: string;
  month: Date;
  events: CalendarEventItem[];
}

/** Eventi già ordinati raggruppati per mese. */
export function groupByMonth(sortedEvents: CalendarEventItem[]): AgendaMonth[] {
  const groups: AgendaMonth[] = [];
  for (const ev of sortedEvents) {
    if (!ev.dtstart) continue;
    const start = new Date(ev.dtstart);
    const monthKey = toMonthKey(start);
    if (groups.at(-1)?.monthKey !== monthKey) {
      groups.push({ monthKey, month: new Date(start.getFullYear(), start.getMonth(), 1), events: [] });
    }
    groups.at(-1)!.events.push(ev);
  }
  return groups;
}

export const eventStartTime = (ev: CalendarEventItem) => ev.dtstart.substring(11, 16);
export const eventEndTime = (ev: CalendarEventItem) => ev.dtend.substring(11, 16);

/** Quando un evento compare in un giorno: l'orario di inizio il primo giorno, "Tutto il giorno" o "Continua" gli altri. */
export const eventWhenLabel = (ev: CalendarEventItem, dateStr: string): string => {
  if (ev.all_day) return 'Tutto il giorno';
  return eventSpan(ev).start === dateStr ? eventStartTime(ev) : 'Continua';
};
