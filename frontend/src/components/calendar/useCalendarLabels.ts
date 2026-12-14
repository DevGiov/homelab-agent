import { useCallback, useEffect, useState } from 'react';
import { calendarApi, type CalendarLabel } from '../../api/calendar';

/** Le etichette degli eventi; `reload` le rilegge (dopo una modifica nella gestione). */
export function useCalendarLabels() {
  const [labels, setLabels] = useState<CalendarLabel[]>([]);

  const reload = useCallback(async () => {
    try {
      setLabels(await calendarApi.getLabels());
    } catch (err) {
      console.error('Errore caricamento etichette:', err);
    }
  }, []);

  useEffect(() => {
    reload();
  }, [reload]);

  return { labels, reload };
}
