// Le schede dei viaggi di una risposta, dalla trace del turno (docs/maps/TRIP_CARD_CONTRACT.md). Qui solo quali viaggi: la
// scheda (TripCard) e la sua mappa si caricano quando serve, e non pesano su chi non le vede.
import React, { Suspense, lazy, useMemo } from 'react';
import type { TraceStep } from '../../utils/toolCards';
import { tripRefs } from '../../utils/tripCards';
import { ErrorBoundary } from '../ErrorBoundary';

const TripCard = lazy(() => import('./TripCard'));

export const MessageTripCards: React.FC<{ trace: ReadonlyArray<TraceStep> | undefined; incognito?: boolean }> = ({ trace, incognito }) => {
  const trips = useMemo(() => tripRefs(trace), [trace]);
  if (trips.length === 0) return null;
  return (
    <div className="mt-2 stack-y-2">
      {trips.map((reference) => (
        <ErrorBoundary key={reference.tripId} title="Scheda del viaggio">
          <Suspense fallback={<p role="status" className="text-xs text-fg-muted">Leggo il viaggio…</p>}>
            <TripCard reference={reference} incognito={incognito} />
          </Suspense>
        </ErrorBoundary>
      ))}
    </div>
  );
};
