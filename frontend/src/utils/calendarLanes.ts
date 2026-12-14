// Corsie degli eventi nelle righe della griglia mensile: un evento tiene la stessa corsia in tutti i giorni che copre,
// così si legge come una barra continua, e due eventi dello stesso giorno non si sovrappongono mai.
import type { CalendarEventItem } from '../api/calendar';
import { eventSpan } from './calendarDates';

/** Il pezzo di un evento dentro una riga (una settimana): da `startCol` a `endCol`, colonne 0-6 comprese. */
export interface LaneBar {
  event: CalendarEventItem;
  lane: number;
  startCol: number;
  endCol: number;
  /** Il primo giorno dell'evento è in questa riga: la barra ha l'estremo sinistro arrotondato. */
  isStart: boolean;
  /** L'ultimo giorno dell'evento è in questa riga: la barra ha l'estremo destro arrotondato. */
  isEnd: boolean;
}

export interface WeekLanes {
  bars: LaneBar[];
  /** Corsie usate dalla riga (la più alta + 1). */
  laneCount: number;
}

/** Cosa mostra un giorno: una cella per corsia (`null` dove non c'è nulla) e quanti eventi restano fuori dal limite. */
export interface DaySlots {
  slots: Array<LaneBar | null>;
  hidden: number;
}

/** Evento di più giorni o "tutto il giorno": va in corsia per primo. */
const isBlock = (ev: CalendarEventItem, days: number) => ev.all_day || days > 1;

const byText = (a: string, b: string) => (a < b ? -1 : a > b ? 1 : 0);

/**
 * Assegna le corsie a una settimana. Prima gli eventi di più giorni e quelli "tutto il giorno", per inizio e poi dal più
 * lungo; poi gli altri per orario di inizio. Ognuno prende la prima corsia libera in tutti i suoi giorni della riga.
 * `weekDates`: i sette `YYYY-MM-DD`, da lunedì.
 */
export function layoutWeekLanes(weekDates: string[], events: CalendarEventItem[]): WeekLanes {
  const first = weekDates[0];
  const last = weekDates[weekDates.length - 1];
  type Item = { ev: CalendarEventItem; start: string; end: string; days: number; block: boolean };
  const items: Item[] = [];
  for (const ev of events) {
    if (!ev.dtstart) continue;
    const { start, end, days } = eventSpan(ev);
    if (end < first || start > last) continue;
    items.push({ ev, start, end, days, block: isBlock(ev, days) });
  }

  items.sort((a, b) => {
    if (a.block !== b.block) return a.block ? -1 : 1;
    if (a.block) {
      // Dentro la riga conta il primo giorno visibile: un evento arrivato dalla settimana prima parte da lunedì
      const aStart = a.start < first ? first : a.start;
      const bStart = b.start < first ? first : b.start;
      return byText(aStart, bStart) || b.days - a.days || byText(a.ev.dtstart, b.ev.dtstart) || byText(a.ev.uid || a.ev.id, b.ev.uid || b.ev.id);
    }
    return byText(a.ev.dtstart, b.ev.dtstart) || byText(a.ev.dtend || '', b.ev.dtend || '') || byText(a.ev.uid || a.ev.id, b.ev.uid || b.ev.id);
  });

  const taken: boolean[][] = []; // taken[corsia][colonna]
  const bars: LaneBar[] = [];
  for (const item of items) {
    const startCol = item.start < first ? 0 : weekDates.indexOf(item.start);
    const endCol = item.end > last ? weekDates.length - 1 : weekDates.indexOf(item.end);
    let lane = 0;
    const free = (l: number) => {
      for (let c = startCol; c <= endCol; c++) if (taken[l]?.[c]) return false;
      return true;
    };
    while (!free(lane)) lane++;
    taken[lane] ??= [];
    for (let c = startCol; c <= endCol; c++) taken[lane][c] = true;
    bars.push({ event: item.ev, lane, startCol, endCol, isStart: item.start >= first, isEnd: item.end <= last });
  }
  return { bars, laneCount: taken.length };
}

/** Le corsie di tutte le righe di una griglia mensile (`dates` ha un numero di giorni multiplo di sette). */
export function layoutMonthLanes(dates: string[], events: CalendarEventItem[]): WeekLanes[] {
  const rows: WeekLanes[] = [];
  for (let i = 0; i < dates.length; i += 7) rows.push(layoutWeekLanes(dates.slice(i, i + 7), events));
  return rows;
}

/**
 * Le corsie di un giorno (colonna `col` della riga), dall'alto. Con `maxLanes` si vedono solo le prime corsie e `hidden`
 * conta gli eventi del giorno nelle altre ("+N"). Le corsie vuote in fondo non si riportano.
 */
export function daySlots(week: WeekLanes, col: number, maxLanes = Infinity): DaySlots {
  const onDay = week.bars.filter((b) => b.startCol <= col && col <= b.endCol);
  const slots: Array<LaneBar | null> = [];
  let hidden = 0;
  for (const bar of onDay) {
    if (bar.lane < maxLanes) slots[bar.lane] = bar;
    else hidden++;
  }
  return { slots: Array.from(slots, (s) => s ?? null), hidden };
}
