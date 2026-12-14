import React from 'react';
import { Clock, MapPin } from 'lucide-react';
import type { CalendarEventItem } from '../../api/calendar';
import {
  DAY_NAMES_SHORT,
  dayLabel,
  eventEndTime,
  eventStartTime,
  MONTH_NAMES,
  toDateKey,
  weekDays,
} from '../../utils/calendarDates';
import { eventColor } from '../../utils/calendarLabels';

interface WeekViewProps {
  currentDate: Date;
  eventsByDate: Map<string, CalendarEventItem[]>;
  onNewEvent: (dateStr: string) => void;
  onOpenEvent: (event: CalendarEventItem) => void;
}

export const WeekView: React.FC<WeekViewProps> = ({ currentDate, eventsByDate, onNewEvent, onOpenEvent }) => {
  const today = toDateKey(new Date());

  return (
    <div className="flex-1 flex flex-col glass-panel border border-border/70 rounded-2xl overflow-hidden shadow-xl bg-panel/30">
      <div className="p-4 border-b border-border/60 bg-panel-header/60 flex items-center justify-between">
        <span className="text-xs font-semibold text-fg-muted uppercase">Vista Settimanale</span>
        <span className="text-xs text-fg-muted">Dettaglio orario appuntamenti</span>
      </div>
      <div className="flex-1 overflow-y-auto p-4 stack-y-4">
        {weekDays(currentDate).map((day, idx) => {
          const dateStr = toDateKey(day);
          const dayEvents = eventsByDate.get(dateStr) ?? [];
          const isToday = dateStr === today;

          return (
            <div
              key={dateStr}
              onClick={() => onNewEvent(dateStr)}
              className={`p-3 rounded-xl border transition cursor-pointer hover:border-accent/40 ${
                isToday ? 'bg-accent/10 border-accent/30' : 'bg-panel/40 border-border/50'
              }`}
            >
              <div className="flex items-center justify-between mb-2">
                <div className="flex items-center gap-2">
                  {/* Da tastiera il giorno è un pulsante, come nella vista mensile: fa quello che fa il clic sulla scheda */}
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      onNewEvent(dateStr);
                    }}
                    aria-label={dayLabel(dateStr, dayEvents.length)}
                    aria-current={isToday ? 'date' : undefined}
                    title="Aggiungi evento qui"
                    className={`text-xs font-bold px-2 py-0.5 rounded-lg cursor-pointer ${isToday ? 'bg-accent text-accent-contrast' : 'bg-input-bg text-fg'}`}
                  >
                    {DAY_NAMES_SHORT[idx]} {day.getDate()} {MONTH_NAMES[day.getMonth()].substring(0, 3)}
                  </button>
                  {isToday && <span className="text-xs text-accent-text font-semibold uppercase tracking-wider">Oggi</span>}
                </div>
                <span className="text-xs text-fg-muted">{dayEvents.length} eventi</span>
              </div>

              {dayEvents.length === 0 ? (
                <p className="text-xs text-fg-muted italic py-1">Nessun impegno pianificato</p>
              ) : (
                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2">
                  {dayEvents.map((ev) => (
                    <button
                      type="button"
                      key={ev.uid || ev.id}
                      onClick={(e) => {
                        e.stopPropagation();
                        onOpenEvent(ev);
                      }}
                      className="text-left cursor-pointer p-2.5 rounded-xl border border-border/60 bg-panel hover:bg-panel-hover flex items-start justify-between gap-2 shadow-xs transition"
                    >
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-1.5 mb-1">
                          <span className="w-2 h-2 rounded-full shrink-0" style={{ backgroundColor: eventColor(ev) }} />
                          <span className="text-xs font-semibold text-fg truncate">{ev.summary}</span>
                          {ev.label && <span className="text-xs text-fg-muted truncate shrink-0 max-w-[40%]">{ev.label.name}</span>}
                        </div>
                        <div className="text-xs text-fg-muted flex items-center gap-2">
                          <span className="flex items-center gap-1">
                            <Clock size={11} />
                            {ev.all_day ? 'Tutto il giorno' : `${eventStartTime(ev)} - ${eventEndTime(ev)}`}
                          </span>
                          {ev.location && (
                            <span className="truncate flex items-center gap-0.5">
                              <MapPin size={11} /> {ev.location}
                            </span>
                          )}
                        </div>
                      </div>
                    </button>
                  ))}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
};
