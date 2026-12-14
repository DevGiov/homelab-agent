import React, { useEffect, useMemo, useRef, useState } from 'react';
import { RefreshCw } from 'lucide-react';
import type { CalendarEventItem } from '../../api/calendar';
import { useCalendarData } from '../../hooks/useCalendarData';
import { useCalendarNavigation } from '../../hooks/useCalendarNavigation';
import { groupByDate, toMonthKey } from '../../utils/calendarDates';
import { AgendaView } from './AgendaView';
import { CalendarManageModal } from './manage/CalendarManageModal';
import { CalendarSidebar } from './CalendarSidebar';
import { CalendarToolbar } from './CalendarToolbar';
import { useCalendarLabels } from './useCalendarLabels';
import { EventModal } from './EventModal';
import { MonthView } from './MonthView';
import { WeekView } from './WeekView';

interface CalendarViewProps {
  /** Evento nominato dalla URL (link `#event-<uid>` dalla chat): si apre appena gli eventi sono caricati. */
  initialEventUid?: string | null;
  /** L'evento della URL è stato chiuso, o non esiste: la URL torna al solo calendario. */
  onClearInitialEvent?: () => void;
  onOpenMobileSidebar?: () => void;
}

type EventEditor = { event: CalendarEventItem | null; date?: string } | null;

export const CalendarView: React.FC<CalendarViewProps> = ({ initialEventUid, onClearInitialEvent, onOpenMobileSidebar }) => {
  const [searchQuery, setSearchQuery] = useState('');
  const [category, setCategory] = useState('all');
  const [isSidebarOpen, setIsSidebarOpen] = useState(false);
  const [isManageOpen, setIsManageOpen] = useState(false);
  const [editor, setEditor] = useState<EventEditor>(null);
  const data = useCalendarData(searchQuery);
  const { labels, reload: reloadLabels } = useCalendarLabels();

  const filteredEvents = useMemo(
    () =>
      data.events.filter(
        (ev) =>
          (data.visibleCalendarIds.size === 0 || data.visibleCalendarIds.has(ev.calendar_id)) &&
          (category === 'all' || ev.category === category)
      ),
    [data.events, data.visibleCalendarIds, category]
  );
  const sortedEvents = useMemo(
    () => [...filteredEvents].sort((a, b) => new Date(a.dtstart).getTime() - new Date(b.dtstart).getTime()),
    [filteredEvents]
  );
  const presentMonths = useMemo(
    () => Array.from(new Set(sortedEvents.filter((ev) => ev.dtstart).map((ev) => toMonthKey(new Date(ev.dtstart))))).sort(),
    [sortedEvents]
  );
  const eventsByDate = useMemo(() => groupByDate(filteredEvents), [filteredEvents]);
  const navigation = useCalendarNavigation(presentMonths);
  const { setCurrentDate } = navigation;

  // Apertura dell'evento della URL appena gli eventi sono caricati, una volta: ricaricarli (sync, salvataggio) non lo
  // riapre. La URL lo nomina finché è aperto, così ricaricare la pagina lo ritrova; se non c'è, la URL si corregge.
  const openedEventUid = useRef<string | null>(null);
  useEffect(() => {
    if (!initialEventUid) {
      openedEventUid.current = null;
      return;
    }
    if (data.isLoading || openedEventUid.current === initialEventUid) return;
    const target = data.events.find((e) => e.uid === initialEventUid || e.id === initialEventUid);
    if (!target) {
      onClearInitialEvent?.();
      return;
    }
    openedEventUid.current = initialEventUid;
    setEditor({ event: target });
    if (target.dtstart) setCurrentDate(new Date(target.dtstart));
  }, [initialEventUid, data.events, data.isLoading, onClearInitialEvent, setCurrentDate]);

  // Un'etichetta cambiata cambia il colore degli eventi che la usano: si rileggono anche gli eventi
  const reloadAfterLabelChange = () => {
    reloadLabels();
    data.reload();
  };

  const newEvent = (date?: string) => setEditor({ event: null, date });
  const openEvent = (event: CalendarEventItem) => setEditor({ event });
  const closeEditor = () => {
    setEditor(null);
    if (initialEventUid) onClearInitialEvent?.();
  };

  return (
    <div className="flex-1 flex flex-col h-full overflow-hidden bg-background relative">
      <CalendarToolbar
        navigation={navigation}
        isSyncing={data.isSyncing}
        isSidebarOpen={isSidebarOpen}
        onSync={data.sync}
        onManageCalendars={() => setIsManageOpen(true)}
        onNewEvent={() => newEvent()}
        onToggleSidebar={() => setIsSidebarOpen(!isSidebarOpen)}
        onOpenMobileSidebar={onOpenMobileSidebar}
      />

      {data.syncMessage && (
        <div className="px-5 py-2 bg-accent/10 border-b border-accent/25 text-xs text-accent-text flex items-center justify-between">
          <span>{data.syncMessage}</span>
          <button onClick={data.dismissSyncMessage} className="text-fg-muted hover:text-fg">
            ✕
          </button>
        </div>
      )}

      <div className="flex-1 flex overflow-hidden relative">
        <CalendarSidebar
          calendars={data.calendars}
          visibleCalendarIds={data.visibleCalendarIds}
          onToggleCalendar={data.toggleCalendar}
          searchQuery={searchQuery}
          onSearchChange={setSearchQuery}
          category={category}
          onCategoryChange={setCategory}
          totalEvents={data.events.length}
          filteredEvents={filteredEvents.length}
          onManageCalendars={() => setIsManageOpen(true)}
          isMobileOpen={isSidebarOpen}
          onCloseMobile={() => setIsSidebarOpen(false)}
        />

        <div className="flex-1 overflow-y-auto p-2 sm:p-6 flex flex-col min-w-0">
          {data.isLoading ? (
            <div className="flex-1 flex items-center justify-center">
              <div className="flex items-center gap-2 text-fg-muted text-sm">
                <RefreshCw size={18} className="animate-spin text-accent-text" />
                <span>Caricamento eventi...</span>
              </div>
            </div>
          ) : navigation.viewMode === 'month' ? (
            <MonthView
              currentDate={navigation.currentDate}
              eventsByDate={eventsByDate}
              onNewEvent={newEvent}
              onOpenEvent={openEvent}
            />
          ) : navigation.viewMode === 'week' ? (
            <WeekView
              currentDate={navigation.currentDate}
              eventsByDate={eventsByDate}
              onNewEvent={newEvent}
              onOpenEvent={openEvent}
            />
          ) : (
            <AgendaView
              events={sortedEvents}
              containerRef={navigation.agendaRefs.container}
              todayMarkerRef={navigation.agendaRefs.todayMarker}
              onNewEvent={() => newEvent()}
              onOpenEvent={openEvent}
            />
          )}
        </div>
      </div>

      <EventModal
        isOpen={editor !== null}
        onClose={closeEditor}
        onSave={data.reload}
        calendars={data.calendars}
        labels={labels}
        eventToEdit={editor?.event ?? null}
        defaultDate={editor?.date}
      />

      {isManageOpen && (
        <CalendarManageModal
          calendars={data.calendars}
          labels={labels}
          onClose={() => setIsManageOpen(false)}
          onCalendarsUpdated={data.reload}
          onLabelsUpdated={reloadAfterLabelChange}
        />
      )}
    </div>
  );
};
