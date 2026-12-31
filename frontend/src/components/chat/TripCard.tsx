// La scheda di un viaggio calcolato con Horizon (docs/maps/TRIP_CARD_CONTRACT.md): qui si vede e si manda altrove (TripActions),
// in Horizon si modifica.
// Nomi e indirizzi arrivano da fuori: sempre testo. Si carica con la prima risposta che ha un viaggio (TripCards).
import React, { Suspense, lazy, useCallback, useEffect, useId, useState } from 'react';
import { ExternalLink, Map as MapIcon, Route } from 'lucide-react';
import type { Trip, TripStop } from '../../api/trips';
import { useTrip } from '../../hooks/useTrip';
import { clockOf, stopLabel, TRIP_MODES, tripDistance, tripDuration, type TripRef } from '../../utils/tripCards';
import { TRIP_ACTION, TripActions } from './TripActions';

/** Da tante tappe in su l'elenco parte chiuso. */
const FOLD_FROM = 5;

/** Il pezzo della mappa non è arrivato (per esempio dopo un aggiornamento): restano le tappe. */
const MissingMap: React.FC<{ trip: Trip; onFail: () => void }> = ({ onFail }) => {
  useEffect(onFail, [onFail]);
  return null;
};

const TripMap = lazy(() => import('./TripMap').catch(() => ({ default: MissingMap })));

const Stop: React.FC<{ stop: TripStop; index: number; count: number; afterShown: boolean }> = ({ stop, index, count, afterShown }) => {
  const between = index > 0 && index < count - 1;
  // Dove non ci si ferma, arrivo e partenza sono la stessa ora
  const leaves = stop.leave && (index === 0 || stop.leave !== stop.arrive);
  const times = [stop.arrive && `arrivo ${clockOf(stop.arrive)}`, leaves && `partenza ${clockOf(stop.leave!)}`].filter(Boolean).join(' · ');
  // Con due sole tappe il tratto è il totale, già scritto sopra; dopo una tappa nascosta non si capirebbe da dove
  const leg = count > 2 && afterShown && stop.seconds !== undefined && stop.meters !== undefined ? `${tripDuration(stop.seconds)} · ${tripDistance(stop.meters)}` : '';
  return (
    <li value={index + 1} className="flex items-start gap-2">
      <span aria-hidden="true" className="mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full border border-border bg-panel text-[10px] font-bold text-fg">
        {stopLabel(index, count)}
      </span>
      <div className="min-w-0">
        {leg && <div className="text-xs text-fg-muted tabular-nums">{leg}</div>}
        <div className="text-xs font-medium text-fg">{stop.name}</div>
        {stop.detail && <div className="text-xs text-fg-muted">{stop.detail}</div>}
        {between && stop.minutes > 0 && (
          <div className="text-xs text-fg-muted">
            {[`${stop.rest ? 'sosta trovata da Horizon, ' : 'sosta di '}${tripDuration(stop.minutes * 60)}`, stop.rest && stop.hours].filter(Boolean).join(' · ')}
          </div>
        )}
        {times && <div className="text-xs text-fg tabular-nums">{times}</div>}
        {stop.unsure && <p className="text-xs text-amber-300">Controlla che sia il posto giusto: {stop.unsure}.</p>}
      </div>
    </li>
  );
};

const Stops: React.FC<{ stops: TripStop[] }> = ({ stops }) => {
  const [open, setOpen] = useState(false);
  const folds = stops.length >= FOLD_FROM;
  // Chiuso: partenza, arrivo e le tappe da controllare
  const shown = stops.map((stop, index) => ({ stop, index })).filter(({ stop, index }) => !folds || open || index === 0 || index === stops.length - 1 || stop.unsure);
  return (
    <>
      <ol aria-label="Tappe" className="list-none p-0 m-0 mt-2 stack-y-1.5">
        {shown.map(({ stop, index }, at) => (
          <Stop key={index} stop={stop} index={index} count={stops.length} afterShown={shown[at - 1]?.index === index - 1} />
        ))}
      </ol>
      {folds && (
        <button type="button" aria-expanded={open} onClick={() => setOpen((v) => !v)} className="min-h-10 px-1 text-xs text-accent-text hover:underline cursor-pointer">
          {open ? 'Mostra meno' : 'Mostra tutte le tappe'}
        </button>
      )}
    </>
  );
};

/** La mappa: da sola, o in incognito solo se la si chiede, perché lo sfondo arriva da un server esterno. */
const MapArea: React.FC<{ trip: Trip; incognito: boolean }> = ({ trip, incognito }) => {
  const [asked, setAsked] = useState(false);
  const [failed, setFailed] = useState(false);
  const fail = useCallback(() => setFailed(true), []);

  if (failed) return <p role="status" className="mt-2 text-xs text-fg-muted">Qui la mappa non si vede. Le tappe sono nell&apos;elenco.</p>;
  if (incognito && !asked) {
    return (
      <div className="mt-2">
        <p className="mb-1.5 text-xs text-fg-muted">In incognito la mappa non parte da sola: lo sfondo arriva da un server esterno, che vede la zona del viaggio.</p>
        <button type="button" onClick={() => setAsked(true)} className={TRIP_ACTION}>
          <MapIcon size={14} aria-hidden="true" /> Mostra la mappa
        </button>
      </div>
    );
  }
  const waiting = <div role="status" className="flex h-60 items-center justify-center rounded-lg bg-panel text-xs text-fg-muted">Carico la mappa…</div>;
  return (
    <div role="group" aria-label={`Mappa: ${trip.title}`} className="mt-2">
      <Suspense fallback={waiting}>
        <TripMap trip={trip} onFail={fail} />
      </Suspense>
    </div>
  );
};

const TripCard: React.FC<{ reference: TripRef; incognito?: boolean }> = ({ reference, incognito = false }) => {
  const state = useTrip(reference.tripId);
  const titleId = useId();
  const trip = state.kind === 'ready' ? state.trip : null;
  const total = trip
    ? [
        `${tripDuration(trip.seconds)} · ${tripDistance(trip.meters)}${TRIP_MODES[trip.mode] ? ` ${TRIP_MODES[trip.mode]}` : ''}`,
        trip.stopped_seconds > 0 && `${tripDuration(trip.seconds + trip.stopped_seconds)} con le soste`,
      ].filter(Boolean).join(' · ')
    : '';

  return (
    // La larghezza chiesta allarga la bolla fino al suo limite anche sotto una risposta di poche parole
    <section aria-labelledby={titleId} className="w-[34rem] max-w-full min-w-0 rounded-xl border border-border bg-panel/60 p-2.5 [overflow-wrap:anywhere]" data-testid="trip-card">
      <h4 id={titleId} className="flex items-start gap-1.5 text-xs font-semibold text-accent-text">
        <Route size={12} aria-hidden="true" className="mt-0.5 shrink-0" />
        <span className="min-w-0">{trip?.title ?? reference.title ?? 'Viaggio'}</span>
      </h4>
      {state.kind === 'loading' && <p role="status" className="mt-1 text-xs text-fg-muted">Leggo il viaggio…</p>}
      {state.kind === 'gone' && <p className="mt-1 text-xs text-fg-muted">Questo viaggio è stato eliminato.</p>}
      {state.kind === 'unavailable' && <p className="mt-1 text-xs text-fg-muted">Il viaggio non si può leggere adesso: riprova più tardi.</p>}
      {trip && (
        <>
          <p className="mt-1 text-sm font-semibold text-fg tabular-nums">{total}</p>
          {trip.late && <p className="text-xs text-amber-300">Partendo a quell&apos;ora arrivi dopo l&apos;orario che hai chiesto.</p>}
          {trip.reordered && <p className="text-xs text-fg-muted">Le tappe sono nell&apos;ordine più veloce.</p>}
          {trip.break_notes?.map((note) => <p key={note} className="text-xs text-amber-300">{note}</p>)}
          <Stops stops={trip.stops} />
          <p className="mt-1.5 text-xs text-fg-muted">Tempi senza il traffico.</p>
          {trip.attribution && <p className="text-xs text-fg-muted">Strade: {trip.attribution}</p>}
          {trip.map_style && <MapArea trip={trip} incognito={incognito} />}
        </>
      )}
      {state.kind !== 'gone' && (trip || reference.mapUrl) && (
        <div className="mt-2 flex flex-wrap gap-2">
          {trip && <TripActions trip={trip} />}
          {reference.mapUrl && (
            <a href={reference.mapUrl} target="_blank" rel="noopener noreferrer" className={TRIP_ACTION}>
              <ExternalLink size={14} aria-hidden="true" /> Apri in Horizon
            </a>
          )}
        </div>
      )}
    </section>
  );
};

export default TripCard;
