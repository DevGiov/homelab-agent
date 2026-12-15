import React, { useEffect, useMemo, useState } from 'react';
import { MapPin, Server } from 'lucide-react';
import { COLLAPSE_AFTER, loadLabelColors } from '../../utils/labelColors';
import { navigate } from '../../hooks/useRoute';
import { formatRoute, isPlainClick } from '../../utils/route';
import {
  labelColorsFromTrace,
  toolCards,
  type CalendarCardData,
  type CardEvent,
  type ContainersCardData,
  type Guest,
  type ToolCard,
  type TraceStep,
} from '../../utils/toolCards';
import { ErrorBoundary } from '../ErrorBoundary';

/**
 * Il colore di ogni etichetta citata: quello che l'evento stesso porta (calendar_get_event), poi quello di una
 * calendar_list_labels dello stesso turno; solo se manca ancora si legge l'elenco delle etichette. Senza colore, il segno è neutro.
 */
function useLabelColors(trace: ReadonlyArray<TraceStep> | undefined, events: CardEvent[]): Record<string, string> {
  const known = useMemo(() => {
    const colors = labelColorsFromTrace(trace);
    for (const e of events) if (e.labelName && e.labelColor) colors[e.labelName.toLowerCase()] = e.labelColor;
    return colors;
  }, [trace, events]);
  const missing = events.some((e) => e.labelName && !known[e.labelName.toLowerCase()]);
  const [fetched, setFetched] = useState<Record<string, string>>({});
  useEffect(() => {
    if (!missing) return;
    let active = true;
    loadLabelColors().then((colors) => active && setFetched(colors));
    return () => {
      active = false;
    };
  }, [missing]);
  return useMemo(() => ({ ...fetched, ...known }), [fetched, known]);
}

// --- Calendario --------------------------------------------------------------------------------------------

const dayTitle = (day: string): string => {
  const [y, m, d] = day.split('-').map(Number);
  return new Date(y, m - 1, d).toLocaleDateString('it-IT', { weekday: 'short', day: 'numeric', month: 'short' });
};

const EventRow: React.FC<{ event: CardEvent; color?: string }> = ({ event: ev, color }) => {
  const route = { view: 'calendar', eventUid: ev.uid } as const;
  const when = ev.allDay ? 'Tutto il giorno' : ev.start ? (ev.end ? `${ev.start}–${ev.end}` : ev.start) : '';
  return (
    <li>
      <a
        href={formatRoute(route)}
        onClick={(e) => {
          if (!isPlainClick(e)) return;
          e.preventDefault();
          navigate(route);
        }}
        title="Apri nel Calendario"
        className="flex items-start gap-2 rounded-lg px-1.5 py-1 hover:bg-panel-hover transition"
      >
        <span className="w-[5.5rem] shrink-0 whitespace-nowrap text-xs text-fg-muted tabular-nums pt-px">{when}</span>
        <span className="min-w-0 flex-1">
          <span className={`block text-xs font-medium text-fg ${ev.cancelled ? 'line-through opacity-70' : ''}`}>{ev.title}</span>
          <span className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
            {ev.location && (
              <span className="flex items-center gap-1 text-xs text-fg-muted">
                <MapPin size={11} aria-hidden="true" className="shrink-0" />
                {ev.location}
              </span>
            )}
            {ev.labelName && (
              <span
                data-testid="event-label"
                className="px-1.5 rounded-md text-xs font-medium border text-fg"
                style={color ? { backgroundColor: `${color}26`, borderColor: `${color}66` } : undefined}
              >
                {ev.labelName}
              </span>
            )}
          </span>
        </span>
      </a>
    </li>
  );
};

const CalendarCard: React.FC<{ data: CalendarCardData; trace: ReadonlyArray<TraceStep> | undefined }> = ({ data, trace }) => {
  const [expanded, setExpanded] = useState(false);
  const colors = useLabelColors(trace, data.events);
  const days = useMemo(() => {
    const byDay = new Map<string, CardEvent[]>();
    for (const e of data.events) byDay.set(e.day, [...(byDay.get(e.day) ?? []), e]);
    return [...byDay.entries()];
  }, [data.events]);

  // Chiusa: i primi giorni interi finché non si superano COLLAPSE_AFTER eventi; il primo giorno c'è sempre (tagliato, se da solo li supera)
  let shown = days;
  if (!expanded && data.events.length > COLLAPSE_AFTER) {
    let count = 0;
    shown = [];
    for (const [day, events] of days) {
      if (shown.length === 0) {
        shown.push([day, events.slice(0, COLLAPSE_AFTER)]);
        count = Math.min(events.length, COLLAPSE_AFTER);
      } else if (count + events.length <= COLLAPSE_AFTER) {
        shown.push([day, events]);
        count += events.length;
      } else break;
    }
  }
  const hidden = data.events.length - shown.reduce((n, [, events]) => n + events.length, 0);
  const returned = data.events.length;
  const partial = data.total !== undefined && data.total > returned;

  return (
    <section className="rounded-xl border border-border bg-panel/60 p-2.5 min-w-0" aria-label="Eventi del calendario">
      <div className="stack-y-2">
        {shown.map(([day, events]) => (
          <div key={day}>
            <h4 className="px-1.5 mb-0.5 text-xs font-semibold text-accent-text capitalize">{dayTitle(day)}</h4>
            <ul className="list-none p-0 m-0 stack-y-0.5">
              {events.map((ev) => (
                <EventRow key={ev.uid} event={ev} color={ev.labelName ? colors[ev.labelName.toLowerCase()] : undefined} />
              ))}
            </ul>
          </div>
        ))}
      </div>
      {(hidden > 0 || expanded) && (
        <button
          type="button"
          aria-expanded={expanded}
          onClick={() => setExpanded((v) => !v)}
          className="mt-2 px-1.5 text-xs text-accent-text hover:underline"
        >
          {expanded ? 'Mostra meno' : `Mostra tutti (${returned} eventi)`}
        </button>
      )}
      {partial && <p className="mt-1.5 px-1.5 text-xs text-fg-muted">{returned} di {data.total} eventi</p>}
    </section>
  );
};

// --- Container ---------------------------------------------------------------------------------------------

const statusColor = (status: string) =>
  status === 'running' ? 'var(--chart-good)' : status === 'stopped' ? 'var(--chart-critical)' : 'var(--chart-warning)';
const statusLabel = (status: string) => (status === 'running' ? 'in esecuzione' : status === 'stopped' ? 'fermo' : status);

function formatBytes(bytes: number): string {
  const gb = bytes / 1024 ** 3;
  if (gb >= 1) return `${gb.toLocaleString('it-IT', { maximumFractionDigits: 1 })} GB`;
  return `${Math.round(bytes / 1024 ** 2).toLocaleString('it-IT')} MB`;
}

const usage = (used?: number, max?: number): string | null =>
  used !== undefined && max !== undefined && max > 0 ? `${formatBytes(used)} / ${formatBytes(max)}` : null;

const GuestChip: React.FC<{ guest: Guest }> = ({ guest: g }) => {
  const metrics = [
    g.cpuPct !== undefined ? ['CPU', `${g.cpuPct.toLocaleString('it-IT', { maximumFractionDigits: 1 })}%`] : null,
    usage(g.mem, g.maxmem) ? ['RAM', usage(g.mem, g.maxmem)!] : null,
    usage(g.disk, g.maxdisk) ? ['Disco', usage(g.disk, g.maxdisk)!] : null,
  ].filter((m): m is string[] => m !== null);
  return (
    <li className="rounded-lg border border-border/80 bg-panel px-2.5 py-1.5 min-w-0" data-status={g.status}>
      <div className="flex items-center gap-1.5">
        <span className="w-2 h-2 rounded-full shrink-0" style={{ backgroundColor: statusColor(g.status) }} aria-hidden="true" />
        <span className="text-xs font-semibold text-fg truncate">{g.name}</span>
        <span className="text-xs text-fg-muted tabular-nums">{g.vmid}</span>
        <span className="ml-auto text-xs text-fg-muted">{statusLabel(g.status)}</span>
      </div>
      {metrics.length > 0 && (
        <dl className="mt-1 grid grid-cols-[auto_1fr] gap-x-2 text-xs text-fg-muted tabular-nums">
          {metrics.map(([k, v]) => (
            <React.Fragment key={k}>
              <dt>{k}</dt>
              <dd className="text-fg/90 m-0">{v}</dd>
            </React.Fragment>
          ))}
        </dl>
      )}
    </li>
  );
};

const ContainersCard: React.FC<{ data: ContainersCardData }> = ({ data }) => {
  const [expanded, setExpanded] = useState(false);
  const many = data.guests.length > COLLAPSE_AFTER;
  const shown = expanded || !many ? data.guests : data.guests.slice(0, COLLAPSE_AFTER);
  return (
    <section className="rounded-xl border border-border bg-panel/60 p-2.5 min-w-0" aria-label="Stato dei container">
      <h4 className="flex items-center gap-1.5 px-0.5 mb-1.5 text-xs font-semibold text-accent-text">
        <Server size={12} aria-hidden="true" /> Container
      </h4>
      <ul className="list-none p-0 m-0 grid gap-1.5 grid-cols-1 sm:grid-cols-2">
        {shown.map((g) => (
          <GuestChip key={g.vmid} guest={g} />
        ))}
      </ul>
      {many && (
        <button type="button" aria-expanded={expanded} onClick={() => setExpanded((v) => !v)} className="mt-2 px-0.5 text-xs text-accent-text hover:underline">
          {expanded ? 'Mostra meno' : `Mostra tutti (${data.guests.length})`}
        </button>
      )}
    </section>
  );
};

// --- Insieme -----------------------------------------------------------------------------------------------

const CardView: React.FC<{ card: ToolCard; trace: ReadonlyArray<TraceStep> | undefined }> = ({ card, trace }) =>
  card.data.kind === 'calendar' ? <CalendarCard data={card.data} trace={trace} /> : <ContainersCard data={card.data} />;

/**
 * Le schede dei dati che il turno ha letto (eventi del calendario, stato dei container), sotto la risposta. Si costruiscono
 * solo dalla trace del messaggio; niente se non c'è un passo riuscito di un tool noto. Ogni scheda ha il suo riparo:
 * un errore nel disegno ne toglie una, non la risposta.
 */
export const MessageToolCards: React.FC<{ trace: ReadonlyArray<TraceStep> | undefined }> = ({ trace }) => {
  const cards = useMemo(() => toolCards(trace), [trace]);
  if (cards.length === 0) return null;
  return (
    <div className="mt-3 stack-y-2" data-testid="message-tool-cards" role="group" aria-label="Dati letti dai tool">
      {cards.map((card) => (
        <ErrorBoundary key={card.key} fallback={<></>}>
          <CardView card={card} trace={trace} />
        </ErrorBoundary>
      ))}
    </div>
  );
};

