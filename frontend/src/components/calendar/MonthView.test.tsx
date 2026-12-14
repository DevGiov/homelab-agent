import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { CalendarEventItem } from '../../api/calendar';
import { groupByDate, toDateKey } from '../../utils/calendarDates';
import { MonthView } from './MonthView';

const event = (id: string, summary: string, dtstart: string, extra: Partial<CalendarEventItem> = {}): CalendarEventItem => ({
  id,
  uid: id,
  calendar_id: 'cal-1',
  summary,
  dtstart,
  dtend: dtstart,
  all_day: false,
  status: 'confirmed',
  ...extra,
});

const events = [
  event('ev-1', 'Riunione di prova', '2026-11-14T09:00:00'),
  event('ev-2', 'Cena di prova', '2026-11-14T20:30:00'),
  event('ev-3', 'Ferie di prova', '2026-11-20T00:00:00', { all_day: true }),
];

/** Larghezza della finestra per `useMediaQuery`: il telefono è sotto 640 px. */
const stubWidth = (px: number) =>
  vi.stubGlobal('matchMedia', (query: string) => ({
    matches: px >= Number(/min-width: (\d+)px/.exec(query)?.[1] ?? 0),
    media: query,
    addEventListener: () => {},
    removeEventListener: () => {},
  }));

const renderMonth = () => {
  const onNewEvent = vi.fn();
  const onOpenEvent = vi.fn();
  const view = render(
    <MonthView currentDate={new Date(2026, 10, 1)} eventsByDate={groupByDate(events)} onNewEvent={onNewEvent} onOpenEvent={onOpenEvent} />,
  );
  return { ...view, onNewEvent, onOpenEvent };
};

describe('MonthView', () => {
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it('ogni giorno è un pulsante col nome del giorno e il numero di eventi; gli eventi sono pulsanti, mai annidati', () => {
    stubWidth(1280);
    const { container } = renderMonth();

    expect(screen.getByRole('button', { name: '14 novembre, 2 eventi' }).textContent).toBe('14');
    expect(screen.getByRole('button', { name: '20 novembre, 1 evento' })).toBeTruthy();
    expect(screen.getByRole('button', { name: '1 novembre, nessun evento' })).toBeTruthy();
    // Anche i giorni dei mesi accanto che completano le settimane
    expect(screen.getByRole('button', { name: '26 ottobre, nessun evento' })).toBeTruthy();
    expect(screen.getByRole('button', { name: /Riunione di prova/ })).toBeTruthy();
    expect(screen.getByRole('button', { name: /Ferie di prova/ })).toBeTruthy();

    // Un pulsante per giorno (6 settimane: l'1 novembre 2026 è domenica) più uno per evento: nessun altro punto di Tab, nessun controllo dentro un altro
    const buttons = Array.from(container.querySelectorAll('button'));
    expect(buttons).toHaveLength(42 + events.length);
    expect(container.querySelectorAll('button button, button a, a button, a a')).toHaveLength(0);
    expect(buttons.filter((b) => !(b.getAttribute('aria-label') || b.textContent?.trim()))).toEqual([]);
    expect(container.querySelectorAll('[tabindex], [role="button"]')).toHaveLength(0);
  });

  it('il giorno di oggi è segnato come data corrente', () => {
    stubWidth(1280);
    const today = new Date();
    render(<MonthView currentDate={today} eventsByDate={new Map()} onNewEvent={vi.fn()} onOpenEvent={vi.fn()} />);
    const current = document.querySelectorAll('[aria-current="date"]');
    expect(current).toHaveLength(1);
    expect(current[0].getAttribute('data-date')).toBe(toDateKey(today));
  });

  it('su desktop il pulsante del giorno crea un evento in quella data, come il clic sulla cella; un evento si apre col suo pulsante', () => {
    stubWidth(1280);
    const { onNewEvent, onOpenEvent } = renderMonth();

    fireEvent.click(screen.getByRole('button', { name: '14 novembre, 2 eventi' }));
    expect(onNewEvent).toHaveBeenCalledTimes(1);
    expect(onNewEvent).toHaveBeenCalledWith('2026-11-14');

    fireEvent.click(screen.getByRole('button', { name: /Cena di prova/ }));
    expect(onOpenEvent).toHaveBeenCalledWith(events[1]);
    expect(onNewEvent).toHaveBeenCalledTimes(1);
  });

  it('su mobile il pulsante del giorno apre e chiude il dettaglio; Chiudi riporta il focus al giorno', () => {
    stubWidth(375);
    const { onNewEvent, onOpenEvent } = renderMonth();
    const day = screen.getByRole('button', { name: '14 novembre, 2 eventi' });
    expect(day.getAttribute('aria-expanded')).toBe('false');

    act(() => day.focus());
    fireEvent.click(day);
    expect(day.getAttribute('aria-expanded')).toBe('true');
    const detail = document.getElementById(day.getAttribute('aria-controls')!)!;
    expect(within(detail).getByText('Eventi: sabato 14 novembre 2026')).toBeTruthy();
    expect(onNewEvent).not.toHaveBeenCalled();

    fireEvent.click(within(detail).getByRole('button', { name: /Riunione di prova/ }));
    expect(onOpenEvent).toHaveBeenCalledWith(events[0]);

    act(() => within(detail).getByRole('button', { name: 'Chiudi' }).focus());
    fireEvent.click(within(detail).getByRole('button', { name: 'Chiudi' }));
    expect(screen.queryByText('Eventi: sabato 14 novembre 2026')).toBeNull();
    expect(day.getAttribute('aria-expanded')).toBe('false');
    expect(document.activeElement).toBe(day);

    fireEvent.click(day);
    fireEvent.click(day);
    expect(screen.queryByText('Eventi: sabato 14 novembre 2026')).toBeNull();
  });
});

describe('MonthView: barre su mobile e corsie', () => {
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  const render14 = (list: CalendarEventItem[]) => {
    stubWidth(375);
    return render(<MonthView currentDate={new Date(2026, 10, 1)} eventsByDate={groupByDate(list)} onNewEvent={vi.fn()} onOpenEvent={vi.fn()} />);
  };
  const cell = (container: HTMLElement, date: string) => container.querySelector(`button[data-date="${date}"]`)!.closest('div.relative') as HTMLElement;
  const bars = (c: HTMLElement) => Array.from(c.querySelectorAll<HTMLElement>('[role="img"]'));

  it('ogni evento è una barra nel suo colore, impilate in ordine; l\'etichetta vince sul colore del calendario', () => {
    const { container } = render14([
      event('a', 'Turno teatro', '2026-11-14T09:00:00', { calendar_color: '#3b82f6', display_color: '#f97316', label: { id: 'l1', name: 'Lavoro teatro', color: '#f97316' } }),
      event('b', 'Cena', '2026-11-14T20:30:00', { calendar_color: '#3b82f6', display_color: '#3b82f6' }),
    ]);
    const found = bars(cell(container, '2026-11-14'));
    expect(found.map((b) => b.getAttribute('aria-label'))).toEqual(['Turno teatro, 09:00', 'Cena, 20:30']);
    expect(found.map((b) => b.style.backgroundColor)).toEqual(['rgb(249, 115, 22)', 'rgb(59, 130, 246)']);
    // Sottili di base, più alte (con il titolo) solo dove la cella è larga: container query, non la larghezza dello schermo
    expect(found[0].className).toContain('h-1');
    expect(found[0].className).toContain('@[5rem]:h-4');
    expect(found[0].textContent).toBe('Turno teatro');
    // Le barre non sono controlli
    expect(found.every((b) => b.tagName === 'DIV' && !b.closest('button'))).toBe(true);
  });

  it('più di tre eventi: tre barre e "+N" con il numero degli altri', () => {
    const list = [1, 2, 3, 4, 5].map((n) => event(`e${n}`, `Evento ${n}`, `2026-11-14T0${n}:00:00`));
    const { container } = render14(list);
    const c = cell(container, '2026-11-14');
    expect(bars(c).map((b) => b.getAttribute('aria-label'))).toEqual(['Evento 1, 01:00', 'Evento 2, 02:00', 'Evento 3, 03:00']);
    const more = within(c).getByText('+2');
    expect(more.textContent).toBe('+2 altri eventi');
    // Esattamente tre: con tre eventi non c'è contatore
    const three = render14(list.slice(0, 3));
    expect(within(cell(three.container, '2026-11-14')).queryByText(/^\+\d/)).toBeNull();
  });

  it('un evento di più giorni è una barra continua: stessa corsia, estremi arrotondati solo dove comincia e finisce', () => {
    const { container } = render14([
      event('ferie', 'Ferie', '2026-11-16', { all_day: true, dtend: '2026-11-19' }), // 16, 17, 18
      event('riunione', 'Riunione', '2026-11-17T10:00:00'),
    ]);
    const day = (d: string) => bars(cell(container, d));
    const [mon, tue, wed, thu] = ['2026-11-16', '2026-11-17', '2026-11-18', '2026-11-19'].map(day);
    expect(mon.map((b) => b.getAttribute('aria-label'))).toEqual(['Ferie, Tutto il giorno']);
    expect(tue.map((b) => b.getAttribute('aria-label'))).toEqual(['Ferie, Tutto il giorno', 'Riunione, 10:00']);
    expect(wed).toHaveLength(1);
    expect(thu).toHaveLength(0);
    expect(mon[0].className).toContain('rounded-l-sm');
    expect(mon[0].className).not.toContain('rounded-r-sm');
    expect(tue[0].className).not.toMatch(/rounded/);
    expect(wed[0].className).toContain('rounded-r-sm');
    expect(wed[0].className).not.toContain('rounded-l-sm');
    expect(tue[0].getAttribute('data-lane')).toBe(mon[0].getAttribute('data-lane'));
    // Il titolo c'è solo nel primo giorno della barra
    expect(mon[0].textContent).toBe('Ferie');
    expect(tue[0].textContent).toBe('');
  });

  it('una corsia lasciata libera in un giorno tiene il posto, così le barre non scendono e salgono', () => {
    // Martedì: la barra lunga è in corsia 0, "Q" in corsia 2 perché la 1 è di "N" lunedì-martedì... mercoledì la 1 è vuota
    const { container } = render14([
      event('M', 'M', '2026-11-16', { all_day: true, dtend: '2026-11-19' }),
      event('N', 'N', '2026-11-16', { all_day: true, dtend: '2026-11-18' }),
      event('Q', 'Q', '2026-11-17', { all_day: true, dtend: '2026-11-19' }),
    ]);
    const wed = cell(container, '2026-11-18');
    expect(bars(wed).map((b) => b.getAttribute('aria-label')?.split(',')[0])).toEqual(['M', 'Q']);
    // Tra le due, una cella vuota nascosta agli schermi
    const strip = wed.querySelector('.\\@container.flex')!;
    expect(strip.children).toHaveLength(3);
    expect(strip.children[1].getAttribute('aria-hidden')).toBe('true');
  });

  it('su desktop le pillole sono le stesse corsie, con il titolo; il pulsante dell\'evento di più giorni è uno solo', () => {
    stubWidth(1280);
    const list = [event('ferie', 'Ferie estive', '2026-11-16', { all_day: true, dtend: '2026-11-19', display_color: '#16a34a' })];
    const onOpenEvent = vi.fn();
    const { container } = render(<MonthView currentDate={new Date(2026, 10, 1)} eventsByDate={groupByDate(list)} onNewEvent={vi.fn()} onOpenEvent={onOpenEvent} />);
    const pills = screen.getAllByRole('button', { name: /Ferie estive/ });
    expect(pills).toHaveLength(1);
    expect(pills[0].style.borderLeft).toContain('3px solid');
    fireEvent.click(pills[0]);
    expect(onOpenEvent).toHaveBeenCalledWith(list[0]);
    // I giorni dopo il primo hanno la barra, aperta anche col clic ma fuori dalla tastiera e dagli schermi
    const wed = cell(container, '2026-11-18');
    const tail = wed.querySelector<HTMLElement>('div[aria-hidden="true"].cursor-pointer')!;
    expect(tail.style.backgroundColor).not.toBe('');
    fireEvent.click(tail);
    expect(onOpenEvent).toHaveBeenCalledTimes(2);
  });

  it('il pannello del giorno su mobile mostra colore ed etichetta, e "Continua" nei giorni dopo il primo', () => {
    render14([
      event('a', 'Trasferta', '2026-11-16T08:00:00', { dtend: '2026-11-18T18:00:00', display_color: '#a855f7', label: { id: 'l', name: 'Lavoro', color: '#a855f7' } }),
    ]);
    const day = screen.getByRole('button', { name: '17 novembre, 1 evento' });
    fireEvent.click(day);
    const detail = document.getElementById(day.getAttribute('aria-controls')!)!;
    const row = within(detail).getByRole('button', { name: /Trasferta/ });
    expect(row.textContent).toContain('Lavoro');
    expect(row.textContent).toContain('Continua');
    expect(row.querySelector<HTMLElement>('span.rounded-full')!.style.backgroundColor).toBe('rgb(168, 85, 247)');
  });
});
