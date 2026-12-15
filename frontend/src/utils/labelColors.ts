import { calendarApi } from '../api/calendar';

/** Oltre questo numero di eventi o di container la scheda si chiude sui primi, con "Mostra tutti". */
export const COLLAPSE_AFTER = 8;

let labelsRequest: Promise<Record<string, string>> | null = null;

/** I colori delle etichette del calendario (l'elenco che usa anche la vista Calendario), letti una volta per sessione. */
export function loadLabelColors(): Promise<Record<string, string>> {
  labelsRequest ??= calendarApi
    .getLabels()
    .then((labels) => Object.fromEntries(labels.map((l) => [l.name.toLowerCase(), l.color])))
    .catch(() => {
      labelsRequest = null; // una volta senza rete non deve togliere i colori per sempre
      return {};
    });
  return labelsRequest;
}

/** Per i test: dimentica i colori già letti. */
export function resetLabelColors(): void {
  labelsRequest = null;
}
