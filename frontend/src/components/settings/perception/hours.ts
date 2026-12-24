// Un intervallo `HH:MM-HH:MM` (ora di Roma), scritto con due campi ora. Vuoto = nessun orario; può passare la mezzanotte.

export interface Hours {
  start: string;
  end: string;
}

export function splitHours(value: string): Hours {
  const [start = '', end = ''] = value ? value.split('-') : [];
  return { start, end };
}

/** La forma del server; null se c'è solo uno dei due campi. */
export function joinHours({ start, end }: Hours): string | null {
  if (!start && !end) return '';
  return start && end ? `${start.slice(0, 5)}-${end.slice(0, 5)}` : null;
}

export const HALF_HOURS_MESSAGE = 'Servono sia l’ora di inizio sia quella di fine.';
