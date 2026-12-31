// La scheda di un viaggio di Horizon (docs/maps/TRIP_CARD_CONTRACT.md): quali passi del turno la fanno nascere e come si
// scrivono durata, distanza e orari. La parte pura; il disegno è in components/chat/TripCards.tsx.
import { isSuccessful, type TraceStep } from './toolCards';

export interface TripRef {
  tripId: string;
  /** Il titolo letto dal turno: si mostra finché il viaggio non è arrivato, o se non arriva. */
  title?: string;
  /** Il link alla pagina di Horizon (`map_url`), solo se è http o https. */
  mapUrl?: string;
}

export const MAX_TRIP_CARDS = 3;

/** Il nome del server MCP non è fisso: conta ciò che segue. */
const TRIP_TOOL = /__trip_(plan|update|get)$/;
const TRIP_ID = /^[0-9a-f]{16}$/;

/** L'indirizzo, se è di una pagina: niente `javascript:`, `data:` e simili, e niente percorsi relativi. */
export function webUrl(value: unknown): string | undefined {
  if (typeof value !== 'string') return undefined;
  try {
    return ['http:', 'https:'].includes(new URL(value).protocol) ? value : undefined;
  } catch {
    return undefined;
  }
}

/** I viaggi di una risposta, uno per viaggio, con ciò che dice il suo ultimo passo: al massimo gli ultimi tre. */
export function tripRefs(trace: ReadonlyArray<TraceStep> | undefined): TripRef[] {
  const found = new Map<string, TripRef>();
  for (const step of trace ?? []) {
    if (!TRIP_TOOL.test(step.tool_name) || !isSuccessful(step)) continue;
    const result = (step.result ?? step.output) as Record<string, unknown>;
    const tripId = result.trip_id;
    if (typeof tripId !== 'string' || !TRIP_ID.test(tripId)) continue;
    // Tolto e rimesso: l'ordine è quello dell'ultima volta
    found.delete(tripId);
    found.set(tripId, { tripId, title: typeof result.title === 'string' ? result.title : undefined, mapUrl: webUrl(result.map_url) });
  }
  return [...found.values()].slice(-MAX_TRIP_CARDS);
}

export function tripDuration(seconds: number): string {
  const minutes = Math.round(seconds / 60);
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  return !hours ? `${minutes} min` : rest ? `${hours} h ${rest} min` : `${hours} h`;
}

export const tripDistance = (meters: number): string =>
  meters < 1000
    ? `${Math.round(meters / 10) * 10} m`
    : `${(meters / 1000).toLocaleString('it-IT', { maximumFractionDigits: meters < 10_000 ? 1 : 0 })} km`;

export const TRIP_MODES: Record<string, string> = { car: 'in auto', bike: 'in bici', foot: 'a piedi' };

/** Il server scrive l'ora del posto: contano le sue cifre, ovunque sia il browser. */
export const clockOf = (iso: string): string => iso.slice(11, 16);

/** Partenza A, arrivo B, in mezzo i numeri. */
export const stopLabel = (index: number, count: number): string => (index === 0 ? 'A' : index === count - 1 ? 'B' : String(index));
