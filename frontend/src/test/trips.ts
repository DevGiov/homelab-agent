// Un viaggio finto e i passi che lo calcolano: paesi e indirizzi inventati.
import type { Trip, TripStop } from '../api/trips';

export const TRIP_ID = '0123456789abcdef';

export const stop = (name: string, more: Partial<TripStop> = {}): TripStop => ({ name, detail: '', lon: 11, lat: 45, minutes: 0, unsure: '', ...more });

export const trip = (more: Partial<Trip> = {}): Trip => ({
  id: TRIP_ID,
  title: 'Borgofinto → Valcerta',
  seconds: 3900,
  stopped_seconds: 0,
  meters: 84_000,
  reordered: false,
  late: false,
  attribution: '© OpenStreetMap contributors',
  mode: 'car',
  map_style: 'https://tiles.example.test/styles/chiara',
  stops: [
    stop('Borgofinto', { detail: 'Via delle Prove', leave: '2027-03-20T09:30+01:00' }),
    stop('Valcerta', { lon: 11.5, lat: 45.6, seconds: 3900, meters: 84_000, line: [[11, 45], [11.5, 45.6]], arrive: '2027-03-20T10:35+01:00' }),
  ],
  ...more,
});

export const tripStep = (tripId = TRIP_ID, more: Record<string, unknown> = {}, tool = 'horizon__trip_plan') => ({
  step_id: 1,
  tool_name: tool,
  args: {},
  result: { trip_id: tripId, title: 'Titolo del turno', map_url: `https://mappe.example.test/t/${tripId}`, ...more },
});
