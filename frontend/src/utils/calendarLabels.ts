// Etichette del calendario: la tavolozza fissa e il colore con cui si disegna un evento.
import type { CalendarEventItem } from '../api/calendar';
import { DEFAULT_CALENDAR_COLOR } from './calendarDates';

export interface PaletteColor {
  key: string;
  name: string;
  color: string;
}

/**
 * La tavolozza delle etichette: la stessa di `backend/app/calendar/labels.py` (PALETTE), che ne tiene anche il colorId di
 * Google più vicino. Un test del backend confronta le due copie: cambiarne una senza l'altra lo fa fallire.
 */
export const LABEL_PALETTE: PaletteColor[] = [
  { key: 'red', name: 'Rosso', color: '#dc2626' },
  { key: 'orange', name: 'Arancione', color: '#f97316' },
  { key: 'yellow', name: 'Giallo', color: '#eab308' },
  { key: 'green', name: 'Verde', color: '#16a34a' },
  { key: 'teal', name: 'Turchese', color: '#14b8a6' },
  { key: 'blue', name: 'Blu', color: '#3b82f6' },
  { key: 'indigo', name: 'Indaco', color: '#6366f1' },
  { key: 'purple', name: 'Viola', color: '#a855f7' },
  { key: 'pink', name: 'Rosa', color: '#ec4899' },
  { key: 'gray', name: 'Grigio', color: '#6b7280' },
];

export const LABEL_NAME_MAX = 40;

export const paletteColorName = (color: string) =>
  LABEL_PALETTE.find((entry) => entry.color === color.toLowerCase())?.name ?? color;

/** Il colore di un evento: quello dell'etichetta, altrimenti quello del calendario (`display_color` lo dà già il backend). */
export function eventColor(ev: Pick<CalendarEventItem, 'display_color' | 'label' | 'calendar_color'>): string {
  return ev.display_color || ev.label?.color || ev.calendar_color || DEFAULT_CALENDAR_COLOR;
}

/** Nero o bianco, a seconda di quale si legge meglio sopra `hex` (luminanza relativa WCAG). */
export function readableTextColor(hex: string): '#000000' | '#ffffff' {
  const m = /^#?([0-9a-f]{6})$/i.exec(hex.trim());
  if (!m) return '#ffffff';
  const [r, g, b] = [0, 2, 4].map((i) => {
    const v = parseInt(m[1].slice(i, i + 2), 16) / 255;
    return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
  });
  const luminance = 0.2126 * r + 0.7152 * g + 0.0722 * b;
  // Il bianco vince finché il suo contrasto (1.05 / (L + 0.05)) supera quello del nero ((L + 0.05) / 0.05)
  return luminance > 0.179 ? '#000000' : '#ffffff';
}
