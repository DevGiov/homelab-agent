// Il viaggio della scheda nella chat (docs/maps/TRIP_CARD_CONTRACT.md): il backend lo rilegge da Horizon.
import { http } from './http';

export interface TripStop {
  name: string;
  detail: string;
  lon: number;
  lat: number;
  minutes: number;
  /** Perché potrebbe non essere il luogo inteso; vuoto se non ci sono dubbi. */
  unsure: string;
  /** Una sosta trovata da Horizon, non una tappa chiesta; con `hours`, se a quell'ora è aperta. */
  rest?: boolean;
  hours?: string;
  /** Dal punto precedente: secondi, metri e linea. Assenti sulla partenza. */
  seconds?: number;
  meters?: number;
  line?: [number, number][];
  /** Ora locale con il suo fuso (`2027-03-20T09:30+01:00`): contano le cifre. */
  arrive?: string;
  leave?: string;
}

export interface Trip {
  id: string;
  title: string;
  seconds: number;
  stopped_seconds: number;
  meters: number;
  reordered: boolean;
  late: boolean;
  attribution: string;
  /** Dove non ha trovato una sosta. */
  break_notes?: string[];
  mode: string;
  map_style: string;
  stops: TripStop[];
}

/** 404 `not_configured` o `not_found`, 502 `unavailable`. */
export const getTrip = (tripId: string): Promise<Trip> => http.get<Trip>(`/trips/${encodeURIComponent(tripId)}`);
