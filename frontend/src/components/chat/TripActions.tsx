// Il viaggio della scheda in calendario e sul telefono (docs/maps/TRIP_CARD_CONTRACT.md, 7). Il backend lo rilegge da Horizon:
// da qui parte solo il suo id. Un pulsante al lavoro o già fatto resta raggiungibile con la tastiera (aria-disabled).
import React, { useEffect, useRef, useState } from 'react';
import { CalendarCheck, CalendarPlus, Check, Loader2, Smartphone } from 'lucide-react';
import { errorCode } from '../../api/http';
import { tripToCalendar, tripToPhone, type Trip } from '../../api/trips';
import { navigate } from '../../hooks/useRoute';
import { formatRoute, isPlainClick } from '../../utils/route';

export const TRIP_ACTION = 'inline-flex items-center gap-1.5 min-h-10 px-3 rounded-lg border border-border bg-panel text-xs font-medium text-fg hover:border-accent transition cursor-pointer';
const HELD = 'aria-disabled:cursor-default aria-disabled:hover:border-border aria-disabled:text-fg-muted';
const RETRY = 'Non è riuscito: riprova tra poco.';

type Step<T> = { kind: 'idle' } | { kind: 'working' } | { kind: 'done'; trip: Trip; value: T } | { kind: 'failed'; trip: Trip; why: string };

/** Una cosa da fare sul viaggio, una volta per pressione. Un errore vale per il viaggio com'era: se cambia, sparisce. */
function useStep<T>(trip: Trip, act: (tripId: string) => Promise<T>, beforeDone?: () => void) {
  const [step, setStep] = useState<Step<T>>({ kind: 'idle' });
  const busy = useRef(false);
  const start = async () => {
    if (busy.current) return;
    busy.current = true;
    setStep({ kind: 'working' });
    try {
      const value = await act(trip.id);
      beforeDone?.();
      setStep({ kind: 'done', trip, value });
    } catch (err) {
      // Le frasi con un codice le scrive il backend per chi legge; il resto è un guasto tecnico
      setStep({ kind: 'failed', trip, why: errorCode(err) ? (err as Error).message : RETRY });
    } finally {
      busy.current = false;
    }
  };
  return { step, start, changed: 'trip' in step && step.trip !== trip };
}

const Working = () => <Loader2 size={14} aria-hidden="true" className="motion-safe:animate-spin" />;

export const TripActions: React.FC<{ trip: Trip }> = ({ trip }) => {
  const calendarButton = useRef<HTMLButtonElement>(null);
  const eventLink = useRef<HTMLAnchorElement>(null);
  const hadFocus = useRef(false);
  const calendar = useStep(trip, tripToCalendar, () => {
    hadFocus.current = document.activeElement === calendarButton.current;
  });
  const phone = useStep(trip, tripToPhone);

  const written = calendar.step.kind === 'done' && !calendar.changed ? calendar.step.value : null;
  const sent = phone.step.kind === 'done' && !phone.changed;
  const working = calendar.step.kind === 'working';
  const sending = phone.step.kind === 'working';

  // Il pulsante diventa un link: chi usa la tastiera resta lì
  useEffect(() => {
    if (written && hadFocus.current) eventLink.current?.focus();
    hadFocus.current = false;
  }, [written]);

  const problems = [calendar, phone].flatMap(({ step, changed }) => (step.kind === 'failed' && !changed ? [step.why] : []));
  const news = [
    written && (written.status === 'updated' ? 'Evento del calendario aggiornato.' : 'Viaggio messo in calendario.'),
    sent && 'Viaggio inviato sul telefono.',
  ].filter(Boolean).join(' ');

  return (
    <>
      {written ? (
        <a
          ref={eventLink}
          href={formatRoute({ view: 'calendar', eventUid: written.uid })}
          onClick={(e) => {
            if (!isPlainClick(e)) return;
            e.preventDefault();
            navigate({ view: 'calendar', eventUid: written.uid });
          }}
          className={TRIP_ACTION}
        >
          <CalendarCheck size={14} aria-hidden="true" /> Apri nel calendario
        </a>
      ) : (
        <button ref={calendarButton} type="button" aria-disabled={working || undefined} onClick={() => void calendar.start()} className={`${TRIP_ACTION} ${HELD}`}>
          {working ? <Working /> : <CalendarPlus size={14} aria-hidden="true" />}
          {working ? 'Metto in calendario…' : calendar.step.kind === 'done' ? 'Aggiorna il calendario' : 'Metti in calendario'}
        </button>
      )}
      <button type="button" aria-disabled={sending || sent || undefined} onClick={() => !sent && void phone.start()} className={`${TRIP_ACTION} ${HELD}`}>
        {sending ? <Working /> : sent ? <Check size={14} aria-hidden="true" /> : <Smartphone size={14} aria-hidden="true" />}
        {sending ? 'Invio…' : sent ? 'Inviato' : 'Manda sul telefono'}
      </button>
      {/* Sempre presente, così chi ascolta sente quando cambia */}
      <div role="status" className={problems.length ? 'order-last basis-full text-xs text-amber-300' : 'sr-only'}>
        {problems.map((why) => <p key={why}>{why}</p>)}
        {news && <p className="sr-only">{news}</p>}
      </div>
    </>
  );
};
