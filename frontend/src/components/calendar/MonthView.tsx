import React, { useId, useMemo, useRef, useState } from 'react';
import { Plus, X } from 'lucide-react';
import type { CalendarEventItem } from '../../api/calendar';
import { useMediaQuery } from '../../hooks/useMediaQuery';
import { buildMonthGrid, DAY_NAMES_SHORT, dayLabel, eventWhenLabel, longDate } from '../../utils/calendarDates';
import { eventColor } from '../../utils/calendarLabels';
import { layoutMonthLanes } from '../../utils/calendarLanes';
import { DesktopDayLanes, MobileDayBars } from './MonthEventBars';

interface MonthViewProps {
  currentDate: Date;
  eventsByDate: Map<string, CalendarEventItem[]>;
  onNewEvent: (dateStr: string) => void;
  onOpenEvent: (event: CalendarEventItem) => void;
}

/**
 * Griglia mensile: pillole degli eventi su desktop, barre sottili e dettaglio del giorno toccato su mobile. Le une e le
 * altre stanno nelle corsie della settimana (`layoutMonthLanes`): un evento tiene la sua in tutti i giorni che copre.
 * Da tastiera ogni giorno è il pulsante col suo numero ("14 novembre, 2 eventi"), che fa quello che fa il clic sulla cella:
 * su desktop un evento nuovo in quella data, su mobile apre e chiude il dettaglio del giorno. Gli eventi sono pulsanti
 * accanto, mai dentro, a quello del giorno. Il clic sul resto della cella resta una comodità per il mouse.
 */
export const MonthView: React.FC<MonthViewProps> = ({ currentDate, eventsByDate, onNewEvent, onOpenEvent }) => {
  const [mobileSelectedDate, setMobileSelectedDate] = useState<string | null>(null);
  const isDesktop = useMediaQuery('(min-width: 640px)', true);
  const detailId = useId();
  const gridRef = useRef<HTMLDivElement>(null);
  const days = useMemo(() => buildMonthGrid(currentDate), [currentDate]);
  // Un evento di più giorni sta nella mappa sotto ognuno dei suoi: per le corsie serve una volta sola
  const weeks = useMemo(() => {
    const unique = new Map<string, CalendarEventItem>();
    for (const list of eventsByDate.values()) for (const ev of list) unique.set(ev.uid || ev.id, ev);
    return layoutMonthLanes(days.map((d) => d.dateStr), [...unique.values()]);
  }, [days, eventsByDate]);
  const selectedEvents = mobileSelectedDate ? eventsByDate.get(mobileSelectedDate) ?? [] : [];

  const handleDayClick = (dateStr: string) => {
    if (isDesktop) onNewEvent(dateStr);
    else setMobileSelectedDate(dateStr === mobileSelectedDate ? null : dateStr);
  };

  const openEvent = (e: React.MouseEvent, ev: CalendarEventItem) => {
    e.stopPropagation();
    onOpenEvent(ev);
  };

  // Chiuso il dettaglio, il focus torna al giorno da cui era stato aperto invece di perdersi col pulsante che sparisce
  const closeDetail = () => {
    const date = mobileSelectedDate;
    setMobileSelectedDate(null);
    gridRef.current?.querySelector<HTMLButtonElement>(`button[data-date="${date}"]`)?.focus();
  };

  return (
    <div className="flex-1 flex flex-col glass-panel border border-border/70 rounded-2xl overflow-hidden shadow-xl bg-panel/30">
      <div className="grid grid-cols-7 border-b border-border/60 bg-panel-header/60 text-center py-2 text-xs font-semibold text-fg-muted">
        {DAY_NAMES_SHORT.map((d, i) => (
          <div key={d} className={i >= 5 ? 'font-normal' : ''}>
            {d}
          </div>
        ))}
      </div>

      <div ref={gridRef} className="grid grid-cols-7 flex-1 auto-rows-fr stack-divide-x stack-divide-y stack-divide-border/40 bg-panel/10">
        {days.map((day, index) => {
          const dayEvents = eventsByDate.get(day.dateStr) ?? [];
          const isSelected = mobileSelectedDate === day.dateStr;
          const [week, col] = [weeks[Math.floor(index / 7)], index % 7];
          return (
            <div
              key={day.dateStr}
              onClick={() => handleDayClick(day.dateStr)}
              className={`min-h-[64px] sm:min-h-[100px] py-1 sm:py-2 flex flex-col transition cursor-pointer hover:bg-panel-hover/40 relative group ${
                !day.isCurrentMonth ? 'bg-bg-secondary/60' : ''
              } ${day.isToday ? 'bg-accent/5' : ''} ${isSelected ? 'ring-2 ring-accent ring-inset' : ''}`}
            >
              <div className="group/day flex items-center justify-between mb-0.5 sm:mb-1 px-1 sm:px-2">
                <button
                  type="button"
                  data-date={day.dateStr}
                  onClick={(e) => {
                    e.stopPropagation();
                    handleDayClick(day.dateStr);
                  }}
                  aria-label={dayLabel(day.dateStr, dayEvents.length)}
                  aria-current={day.isToday ? 'date' : undefined}
                  aria-expanded={isDesktop ? undefined : isSelected}
                  aria-controls={!isDesktop && isSelected ? detailId : undefined}
                  title={isDesktop ? 'Aggiungi evento qui' : undefined}
                  className={`text-xs font-medium w-5 h-5 sm:w-6 sm:h-6 flex items-center justify-center rounded-full transition cursor-pointer ${
                    day.isToday
                      ? 'bg-accent text-accent-contrast font-bold shadow-xs shadow-accent/40'
                      : day.isCurrentMonth
                        ? 'text-fg'
                        : 'text-fg-muted group-hover:text-fg'
                  }`}
                >
                  {day.dayNumber}
                </button>
                {/* Solo un segno: il clic passa alla cella, e da tastiera aggiunge il pulsante del giorno, che lo fa comparire */}
                <span
                  aria-hidden="true"
                  className="pointer-events-none can-hover:opacity-0 group-hover:opacity-100 group-focus-within/day:opacity-100 p-0.5 text-fg-muted rounded-sm transition hidden sm:block"
                >
                  <Plus size={13} />
                </span>
              </div>

              <MobileDayBars week={week} col={col} dateStr={day.dateStr} />
              <DesktopDayLanes week={week} col={col} dateStr={day.dateStr} onOpenEvent={onOpenEvent} />
            </div>
          );
        })}
      </div>

      {mobileSelectedDate && (
        <div id={detailId} className="sm:hidden border-t border-border/70 p-3 bg-panel/95 stack-y-2">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-fg">Eventi: {longDate(mobileSelectedDate)}</span>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => onNewEvent(mobileSelectedDate)}
                className="text-xs text-accent-text font-medium hover:underline flex items-center gap-1"
              >
                <Plus size={12} /> Aggiungi
              </button>
              <button type="button" onClick={closeDetail} aria-label="Chiudi" className="text-fg-muted hover:text-fg p-1">
                <X size={14} />
              </button>
            </div>
          </div>

          <div className="stack-y-1.5 max-h-36 overflow-y-auto">
            {selectedEvents.length === 0 ? (
              <p className="text-xs text-fg-muted italic py-1">Nessun evento in questa data.</p>
            ) : (
              selectedEvents.map((ev) => (
                <button
                  type="button"
                  key={ev.uid || ev.id}
                  onClick={(e) => openEvent(e, ev)}
                  className="w-full text-left p-2 rounded-lg bg-panel-hover/50 border border-border/50 flex items-center justify-between text-xs cursor-pointer focus-visible:outline-offset-[-2px]"
                >
                  <span className="flex items-center gap-2 min-w-0">
                    <span className="w-2 h-2 rounded-full shrink-0" style={{ backgroundColor: eventColor(ev) }} />
                    <span className="font-medium text-fg truncate">{ev.summary}</span>
                    {ev.label && <span className="text-fg-muted truncate shrink-0 max-w-[35%]">{ev.label.name}</span>}
                  </span>
                  <span className="text-xs text-fg-muted tabular-nums shrink-0">{eventWhenLabel(ev, mobileSelectedDate)}</span>
                </button>
              ))
            )}
          </div>
        </div>
      )}
    </div>
  );
};
