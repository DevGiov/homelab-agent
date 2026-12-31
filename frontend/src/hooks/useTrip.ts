// Il viaggio com'è adesso. Ogni scheda che compare lo rilegge, e ciò che arriva vale per tutte quelle dello stesso viaggio:
// quando una risposta lo cambia, anche la scheda di una risposta più in alto mostra quello nuovo.
import { useEffect, useState } from 'react';
import { errorCode } from '../api/http';
import { getTrip, type Trip } from '../api/trips';

export type TripState =
  | { kind: 'loading' }
  | { kind: 'ready'; trip: Trip }
  /** Eliminato da Horizon. */
  | { kind: 'gone' }
  /** Il backend non ha l'indirizzo di Horizon. */
  | { kind: 'off' }
  | { kind: 'unavailable' };

const cards = new Map<string, Set<(next: TripState) => void>>();

const failure = (err: unknown): TripState => {
  const code = errorCode(err);
  return { kind: code === 'not_found' ? 'gone' : code === 'not_configured' ? 'off' : 'unavailable' };
};

/** Ciò che la scheda mostra dopo una nuova lettura. */
function after(shown: TripState, next: TripState): TripState {
  if (shown.kind !== 'ready') return next;
  // Un Horizon che non risponde non cancella ciò che si vede
  if (next.kind === 'unavailable') return shown;
  // Lo stesso viaggio resta lo stesso oggetto: la mappa non si ridisegna
  return next.kind === 'ready' && JSON.stringify(next.trip) === JSON.stringify(shown.trip) ? shown : next;
}

export function useTrip(tripId: string): TripState {
  const [state, setState] = useState<TripState>({ kind: 'loading' });
  useEffect(() => {
    const show = (next: TripState) => setState((shown) => after(shown, next));
    const same = cards.get(tripId) ?? new Set();
    cards.set(tripId, same.add(show));
    const publish = (next: TripState) => cards.get(tripId)?.forEach((card) => card(next));
    getTrip(tripId).then((trip) => publish({ kind: 'ready', trip }), (err) => publish(failure(err)));
    return () => {
      same.delete(show);
      if (same.size === 0) cards.delete(tripId);
    };
  }, [tripId]);
  return state;
}
