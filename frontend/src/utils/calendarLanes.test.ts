import { describe, expect, it } from 'vitest';
import type { CalendarEventItem } from '../api/calendar';
import { buildMonthGrid, eventSpan, groupByDate } from './calendarDates';
import { daySlots, layoutMonthLanes, layoutWeekLanes, type LaneBar } from './calendarLanes';

const ev = (id: string, dtstart: string, dtend: string = dtstart, extra: Partial<CalendarEventItem> = {}): CalendarEventItem => ({
  id,
  uid: id,
  calendar_id: 'cal-1',
  summary: id,
  dtstart,
  dtend,
  all_day: false,
  status: 'confirmed',
  ...extra,
});

// Settimana da lunedì 9 a domenica 15 novembre 2026
const WEEK = ['2026-11-09', '2026-11-10', '2026-11-11', '2026-11-12', '2026-11-13', '2026-11-14', '2026-11-15'];
const laneOf = (bars: LaneBar[], id: string) => bars.find((b) => b.event.id === id)!;

describe('eventSpan', () => {
  it('un evento con orari nello stesso giorno copre quel giorno', () => {
    expect(eventSpan(ev('a', '2026-11-12T09:00:00', '2026-11-12T10:00:00'))).toEqual({ start: '2026-11-12', end: '2026-11-12', days: 1 });
    expect(eventSpan(ev('a', '2026-11-12T09:00:00', '2026-11-12T09:00:00')).days).toBe(1);
  });

  it('la fine esclusiva di iCalendar (giorno dopo, senza orario o a mezzanotte) non conta come giorno', () => {
    expect(eventSpan(ev('a', '2026-11-12', '2026-11-13', { all_day: true }))).toEqual({ start: '2026-11-12', end: '2026-11-12', days: 1 });
    expect(eventSpan(ev('a', '2026-11-12', '2026-11-15', { all_day: true }))).toEqual({ start: '2026-11-12', end: '2026-11-14', days: 3 });
    expect(eventSpan(ev('a', '2026-11-12T00:00:00', '2026-11-13T00:00:00')).days).toBe(1);
  });

  it('una fine alle 23:59 dell\'ultimo giorno conta quel giorno, anche a cavallo del mese', () => {
    expect(eventSpan(ev('a', '2026-11-29T00:00:00', '2026-12-02T23:59:59'))).toEqual({ start: '2026-11-29', end: '2026-12-02', days: 4 });
    expect(eventSpan(ev('a', '2026-11-30T22:00:00', '2026-12-01T02:00:00')).days).toBe(2);
  });

  it('una fine prima dell\'inizio o un evento lunghissimo non rompono la griglia', () => {
    expect(eventSpan(ev('a', '2026-11-12T10:00:00', '2026-11-10T10:00:00')).days).toBe(1);
    expect(eventSpan(ev('a', '2026-01-01T10:00:00', '2030-01-01T10:00:00')).days).toBe(62);
  });
});

describe('groupByDate con eventi di più giorni', () => {
  it('un evento compare in ognuno dei suoi giorni', () => {
    const map = groupByDate([ev('ferie', '2026-11-10', '2026-11-13', { all_day: true }), ev('cena', '2026-11-11T20:00:00')]);
    expect(map.get('2026-11-10')?.map((e) => e.id)).toEqual(['ferie']);
    expect(map.get('2026-11-11')?.map((e) => e.id)).toEqual(['ferie', 'cena']);
    expect(map.get('2026-11-12')?.map((e) => e.id)).toEqual(['ferie']);
    expect(map.has('2026-11-13')).toBe(false);
  });
});

describe('layoutWeekLanes', () => {
  it('eventi dello stesso giorno stanno in corsie diverse, per orario di inizio', () => {
    const { bars, laneCount } = layoutWeekLanes(WEEK, [
      ev('tardi', '2026-11-12T20:30:00'),
      ev('presto', '2026-11-12T09:00:00'),
      ev('meta', '2026-11-12T13:00:00'),
    ]);
    expect(laneCount).toBe(3);
    expect(['presto', 'meta', 'tardi'].map((id) => laneOf(bars, id).lane)).toEqual([0, 1, 2]);
  });

  it('eventi di giorni diversi riusano la stessa corsia', () => {
    const { bars, laneCount } = layoutWeekLanes(WEEK, [ev('a', '2026-11-09T09:00:00'), ev('b', '2026-11-10T09:00:00'), ev('c', '2026-11-15T09:00:00')]);
    expect(laneCount).toBe(1);
    expect(bars.every((b) => b.lane === 0 && b.startCol === b.endCol)).toBe(true);
  });

  it('un evento di più giorni tiene la stessa corsia in tutti i suoi giorni, e passa avanti agli eventi con orario', () => {
    const { bars } = layoutWeekLanes(WEEK, [
      ev('colloquio', '2026-11-11T09:00:00'),
      ev('trasferta', '2026-11-10T08:00:00', '2026-11-12T18:00:00'),
    ]);
    const trip = laneOf(bars, 'trasferta');
    expect([trip.lane, trip.startCol, trip.endCol]).toEqual([0, 1, 3]);
    expect(laneOf(bars, 'colloquio').lane).toBe(1);
    expect(trip.isStart && trip.isEnd).toBe(true);
  });

  it('prima i lunghi dello stesso inizio, poi quelli che iniziano dopo; l\'ordine di arrivo non conta', () => {
    const events = [
      ev('breve', '2026-11-10', '2026-11-12', { all_day: true }), // 10-11
      ev('lungo', '2026-11-10', '2026-11-14', { all_day: true }), // 10-13
      ev('dopo', '2026-11-11', '2026-11-13', { all_day: true }), // 11-12
      ev('prima', '2026-11-09', '2026-11-10', { all_day: true }), // 9
    ];
    const a = layoutWeekLanes(WEEK, events).bars.map((b) => [b.event.id, b.lane]);
    const b = layoutWeekLanes(WEEK, [...events].reverse()).bars.map((x) => [x.event.id, x.lane]);
    expect(Object.fromEntries(a)).toEqual({ prima: 0, lungo: 0, breve: 1, dopo: 2 });
    expect(Object.fromEntries(b)).toEqual(Object.fromEntries(a));
  });

  it('tutto il giorno e con orario: il tutto-il-giorno prende le corsie prima, anche se l\'altro inizia prima', () => {
    const { bars } = layoutWeekLanes(WEEK, [
      ev('alba', '2026-11-12T06:00:00'),
      ev('ferie', '2026-11-12', '2026-11-13', { all_day: true }),
    ]);
    expect(laneOf(bars, 'ferie').lane).toBe(0);
    expect(laneOf(bars, 'alba').lane).toBe(1);
  });

  it('una corsia libera in mezzo si riempie con l\'evento che ci sta', () => {
    const { bars, laneCount } = layoutWeekLanes(WEEK, [
      ev('a', '2026-11-09', '2026-11-11', { all_day: true }), // 9-10 corsia 0
      ev('b', '2026-11-09', '2026-11-12', { all_day: true }), // 9-11 corsia 0? più lungo: prima
      ev('c', '2026-11-11', '2026-11-13', { all_day: true }), // 11-12
    ]);
    // b (3 giorni) prende la 0 per 9-11; a (2 giorni) la 1 per 9-10; c parte l'11: la 0 è occupata da b, la 1 è libera
    expect([laneOf(bars, 'b').lane, laneOf(bars, 'a').lane, laneOf(bars, 'c').lane]).toEqual([0, 1, 1]);
    expect(laneCount).toBe(2);
  });

  it('un evento che continua dalla settimana prima o nella successiva ha l\'estremo aperto da quel lato', () => {
    const { bars } = layoutWeekLanes(WEEK, [ev('lungo', '2026-11-05', '2026-11-18', { all_day: true })]);
    expect(bars).toHaveLength(1);
    expect(bars[0]).toMatchObject({ startCol: 0, endCol: 6, isStart: false, isEnd: false });

    const [w1, w2] = layoutMonthLanes(['2026-11-02', '2026-11-03', '2026-11-04', '2026-11-05', '2026-11-06', '2026-11-07', '2026-11-08', ...WEEK], [
      ev('ponte', '2026-11-07T10:00:00', '2026-11-10T10:00:00'),
    ]);
    expect(w1.bars[0]).toMatchObject({ startCol: 5, endCol: 6, isStart: true, isEnd: false });
    expect(w2.bars[0]).toMatchObject({ startCol: 0, endCol: 1, isStart: false, isEnd: true });
  });

  it('gli eventi fuori dalla settimana sono ignorati', () => {
    const { bars, laneCount } = layoutWeekLanes(WEEK, [ev('prima', '2026-11-08T10:00:00'), ev('dopo', '2026-11-16T10:00:00'), ev('senza', '')]);
    expect(bars).toEqual([]);
    expect(laneCount).toBe(0);
  });

  it('un evento di più giorni che continua tra due settimane tiene la sua corsia in ogni riga', () => {
    const dates = buildMonthGrid(new Date(2026, 10, 1)).map((d) => d.dateStr);
    const rows = layoutMonthLanes(dates, [
      ev('x', '2026-11-02T09:00:00'),
      ev('y', '2026-11-02T09:30:00'),
      ev('ferie', '2026-11-05', '2026-11-12', { all_day: true }), // dal 5 all'11 novembre: due righe
    ]);
    expect(rows).toHaveLength(dates.length / 7);
    // Riga 1 (da lunedì 26 ottobre... l'1 novembre è domenica): la riga col 2 novembre è la seconda
    const row = rows.find((r) => r.bars.some((b) => b.event.id === 'ferie' && b.isStart))!;
    const next = rows[rows.indexOf(row) + 1];
    expect(row.bars.find((b) => b.event.id === 'ferie')).toMatchObject({ lane: 0, endCol: 6, isEnd: false });
    expect(next.bars.find((b) => b.event.id === 'ferie')).toMatchObject({ lane: 0, startCol: 0, isStart: false, isEnd: true });
  });
});

describe('daySlots', () => {
  const week = layoutWeekLanes(WEEK, [
    ev('trasferta', '2026-11-10T08:00:00', '2026-11-12T18:00:00'),
    ev('a', '2026-11-11T09:00:00'),
    ev('b', '2026-11-11T10:00:00'),
    ev('c', '2026-11-11T11:00:00'),
    ev('d', '2026-11-11T12:00:00'),
    ev('e', '2026-11-11T13:00:00'),
  ]);

  it('una cella per corsia, e le corsie vuote in fondo non ci sono', () => {
    const tue = daySlots(week, 1);
    expect(tue.slots.map((s) => s?.event.id)).toEqual(['trasferta']);
    expect(tue.hidden).toBe(0);
    expect(daySlots(week, 5)).toEqual({ slots: [], hidden: 0 });
  });

  it('con più di tre eventi mostra le prime tre corsie e conta gli altri', () => {
    const wed = daySlots(week, 2, 3);
    expect(wed.slots.map((s) => s?.event.id)).toEqual(['trasferta', 'a', 'b']);
    expect(wed.hidden).toBe(3);
    expect(daySlots(week, 2).hidden).toBe(0);
    expect(daySlots(week, 2).slots).toHaveLength(6);
  });

  it('una corsia vuota tra due occupate resta una cella vuota, perché le barre non cambino corsia da un giorno all\'altro', () => {
    const w = layoutWeekLanes(WEEK, [
      ev('M', '2026-11-09', '2026-11-12', { all_day: true }), // lunedì-mercoledì, corsia 0
      ev('N', '2026-11-09', '2026-11-11', { all_day: true }), // lunedì-martedì, corsia 1
      ev('Q', '2026-11-10', '2026-11-12', { all_day: true }), // martedì-mercoledì: 0 e 1 occupate martedì, quindi corsia 2
    ]);
    expect(w.bars.map((b) => [b.event.id, b.lane])).toEqual([['M', 0], ['N', 1], ['Q', 2]]);
    expect(daySlots(w, 2).slots.map((s) => s?.event.id ?? null)).toEqual(['M', null, 'Q']);
    // Il limite di corsie guarda la corsia, non il numero degli eventi: Q (corsia 2) è fuori da un limite di 2
    expect(daySlots(w, 2, 2)).toMatchObject({ hidden: 1 });
  });
});
