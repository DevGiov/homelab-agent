import React from 'react';
import type { CalendarEventItem } from '../../api/calendar';
import { eventWhenLabel as whenLabel } from '../../utils/calendarDates';
import { eventColor, readableTextColor } from '../../utils/calendarLabels';
import { daySlots, type LaneBar, type WeekLanes } from '../../utils/calendarLanes';

/** Barre di un giorno su mobile: al massimo queste corsie, poi "+N". */
const MOBILE_LANES = 3;

interface DayBarsProps {
  week: WeekLanes;
  /** Colonna del giorno nella sua riga (0 = lunedì). */
  col: number;
  dateStr: string;
}

const isFirstDay = (bar: LaneBar, col: number) => bar.isStart && col === bar.startCol;
const isLastDay = (bar: LaneBar, col: number) => bar.isEnd && col === bar.endCol;

/**
 * Mobile: una barra sottile per evento, a tutta larghezza della cella e impilata dall'alto, nel colore dell'evento. Dove la
 * cella è abbastanza larga (container query) la barra è più alta e mostra l'inizio del titolo. Gli estremi sono arrotondati
 * solo dove l'evento comincia e finisce davvero; negli altri giorni la barra tocca il bordo e prosegue nella cella accanto.
 * Le barre non sono controlli: il tocco passa alla cella, che apre il dettaglio del giorno con gli eventi.
 */
export const MobileDayBars: React.FC<DayBarsProps> = ({ week, col, dateStr }) => {
  const { slots, hidden } = daySlots(week, col, MOBILE_LANES);
  return (
    <div className="@container flex sm:hidden flex-col gap-px mt-1">
      {slots.map((bar, lane) => {
        if (!bar) return <div key={`gap-${lane}`} aria-hidden="true" className="h-1 @[5rem]:h-4" />;
        const ev = bar.event;
        const color = eventColor(ev);
        const first = isFirstDay(bar, col);
        const last = isLastDay(bar, col);
        return (
          <div
            key={ev.uid || ev.id}
            role="img"
            aria-label={`${ev.summary}, ${whenLabel(ev, dateStr)}`}
            data-lane={bar.lane}
            className={`h-1 @[5rem]:h-4 overflow-hidden ${first ? 'ml-0.5 rounded-l-sm' : ''} ${last ? 'mr-0.5 rounded-r-sm' : ''}`}
            style={{ backgroundColor: color, color: readableTextColor(color) }}
          >
            {col === bar.startCol && (
              <span aria-hidden="true" className="hidden @[5rem]:block px-1 text-xs leading-4 truncate">
                {ev.summary}
              </span>
            )}
          </div>
        );
      })}
      {hidden > 0 && (
        <span className="text-xs text-fg-muted font-bold leading-none text-center">
          +{hidden}
          <span className="sr-only"> altri eventi</span>
        </span>
      )}
    </div>
  );
};

interface DesktopLanesProps extends DayBarsProps {
  onOpenEvent: (event: CalendarEventItem) => void;
}

/**
 * Desktop: le stesse corsie del mobile, con le pillole coi titoli. Un evento di più giorni è una pillola unica: titolo nel
 * primo giorno (e all'inizio di ogni riga), poi la sola barra, senza margini dove prosegue.
 */
export const DesktopDayLanes: React.FC<DesktopLanesProps> = ({ week, col, dateStr, onOpenEvent }) => {
  const { slots } = daySlots(week, col);
  return (
    // Container: nelle celle strette il titolo dell'evento ha la precedenza sull'ora
    <div className="@container hidden sm:flex flex-col gap-1 flex-1 overflow-y-auto max-h-[110px]">
      {slots.map((bar, lane) => {
        if (!bar) return <div key={`gap-${lane}`} aria-hidden="true" className="h-6 shrink-0" />;
        const ev = bar.event;
        const color = eventColor(ev);
        const first = isFirstDay(bar, col);
        const last = isLastDay(bar, col);
        const time = whenLabel(ev, dateStr);
        const shape = `${first ? 'ml-2 rounded-l-md' : ''} ${last ? 'mr-2 rounded-r-md' : ''}`;
        const style = { backgroundColor: `${color}20`, borderLeft: first ? `3px solid ${color}` : undefined, color: 'var(--fg)' };
        const open = (e: React.MouseEvent) => {
          e.stopPropagation();
          onOpenEvent(ev);
        };

        // Giorni di mezzo o finali: solo la barra, che col clic apre l'evento; il pulsante con il nome è quello del primo giorno
        if (col !== bar.startCol) {
          return <div key={ev.uid || ev.id} aria-hidden="true" onClick={open} className={`h-6 shrink-0 cursor-pointer ${shape}`} style={style} />;
        }
        return (
          // L'anello del focus va dentro la pillola: fuori lo taglierebbe l'elenco scorrevole
          <button
            type="button"
            key={ev.uid || ev.id}
            data-lane={bar.lane}
            onClick={open}
            className={`h-6 shrink-0 text-left px-2 rounded-md text-xs leading-tight font-medium truncate flex items-center gap-1.5 transition shadow-xs cursor-pointer focus-visible:outline-offset-[-2px] ${
              first ? 'ml-2' : 'rounded-l-none'
            } ${last ? 'mr-2' : 'rounded-r-none'}`}
            style={style}
            title={`${time} - ${ev.summary}${ev.location ? ` @ ${ev.location}` : ''}${ev.label ? ` [${ev.label.name}]` : ''}`}
          >
            <span className="w-1.5 h-1.5 rounded-full shrink-0" style={{ backgroundColor: color }} />
            <span className="hidden @[8rem]:inline text-xs text-fg-muted shrink-0 tabular-nums">{ev.all_day ? 'Giornata' : time}</span>
            <span className="truncate min-w-0">{ev.summary}</span>
          </button>
        );
      })}
    </div>
  );
};
