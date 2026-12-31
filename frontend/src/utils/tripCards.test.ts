import { describe, expect, it } from 'vitest';
import type { TraceStep } from './toolCards';
import { clockOf, stopLabel, tripDistance, tripDuration, tripRefs, webUrl } from './tripCards';

const id = (n: number) => n.toString(16).padStart(16, '0');
const step = (tool_name: string, trip_id: unknown, more: Partial<TraceStep> = {}, result: Record<string, unknown> = {}): TraceStep => ({
  tool_name,
  result: { trip_id, title: `Viaggio ${String(trip_id)}`, map_url: `https://mappe.example.test/t/${String(trip_id)}`, ...result },
  ...more,
});
const ids = (trace: TraceStep[]) => tripRefs(trace).map((t) => t.tripId);

describe('i viaggi di una risposta', () => {
  it('contano trip_plan, trip_update e trip_get di un server, con qualunque nome', () => {
    expect(ids([step('horizon__trip_plan', id(1)), step('mappe__trip_update', id(2)), step('a__b__trip_get', id(3))])).toEqual([id(1), id(2), id(3)]);
  });

  it('non contano altri strumenti, né un nome senza server', () => {
    expect(ids([step('trip_plan', id(1)), step('horizon__trip_delete', id(2)), step('horizon__places_search', id(3)), step('horizon__trip_planner', id(4)), step('horizon__old_trip_plan', id(5))])).toEqual([]);
  });

  it('solo i passi riusciti', () => {
    const tool = 'horizon__trip_plan';
    expect(
      ids([
        step(tool, id(1), { error: 'rotto' }),
        step(tool, id(2), { approval_required: true }),
        step(tool, id(3), { duplicate_blocked: true }),
        step(tool, id(4), {}, { error: 'non trovo il luogo' }),
        { tool_name: tool },
      ]),
    ).toEqual([]);
  });

  it('solo un id di 16 cifre esadecimali', () => {
    const tool = 'horizon__trip_get';
    expect(ids([step(tool, '0123456789ABCDEF'), step(tool, '0123456789abcde'), step(tool, `${id(1)}0`), step(tool, `../${id(1)}`), step(tool, 1234), { tool_name: tool, result: { trips: [] } }])).toEqual([]);
  });

  it('lo stesso viaggio una volta sola, con ciò che dice il suo ultimo passo', () => {
    const refs = tripRefs([
      step('h__trip_plan', id(1)),
      step('h__trip_plan', id(2)),
      step('h__trip_update', id(1), {}, { title: 'Dopo', map_url: 'https://mappe.example.test/t/dopo' }),
    ]);
    expect(refs).toEqual([
      { tripId: id(2), title: `Viaggio ${id(2)}`, mapUrl: `https://mappe.example.test/t/${id(2)}` },
      { tripId: id(1), title: 'Dopo', mapUrl: 'https://mappe.example.test/t/dopo' },
    ]);
  });

  it('al massimo le ultime tre', () => {
    expect(ids([1, 2, 3, 4, 5].map((n) => step('h__trip_plan', id(n))))).toEqual([id(3), id(4), id(5)]);
  });

  it('legge anche `output`, e senza trace non c’è nulla', () => {
    expect(ids([{ tool_name: 'h__trip_plan', output: { trip_id: id(7) } }])).toEqual([id(7)]);
    expect(tripRefs(undefined)).toEqual([]);
  });

  it('il link è solo di una pagina http o https', () => {
    expect(webUrl('http://mappe.example.test/t/1')).toBe('http://mappe.example.test/t/1');
    expect(webUrl('HTTPS://mappe.example.test')).toBe('HTTPS://mappe.example.test');
    for (const bad of ['javascript:alert(1)', 'data:text/html,x', 'ftp://mappe.example.test', '/t/1', 'mappe.example.test/t/1', '', 3, undefined]) expect(webUrl(bad)).toBeUndefined();
    expect(tripRefs([step('h__trip_plan', id(1), {}, { map_url: 'javascript:alert(1)' })])[0].mapUrl).toBeUndefined();
  });
});

describe('come si scrive un viaggio', () => {
  it('durata, distanza, ora del posto e segni delle tappe', () => {
    expect([tripDuration(540), tripDuration(3900), tripDuration(7200)]).toEqual(['9 min', '1 h 5 min', '2 h']);
    expect([tripDistance(843), tripDistance(2440), tripDistance(84_400)]).toEqual(['840 m', '2,4 km', '84 km']);
    expect(clockOf('2027-03-20T09:05+01:00')).toBe('09:05');
    expect([0, 1, 2, 3].map((i) => stopLabel(i, 4))).toEqual(['A', '1', '2', 'B']);
  });
});
