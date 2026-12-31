import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { jsonResponse, mockBackend } from '../../test/backend';
import { stop, trip, TRIP_ID, tripStep } from '../../test/trips';
import { MessageTripCards } from './TripCards';
import './TripCard';

// La mappa ha i suoi test: qui non serve
vi.mock('./TripMap', () => ({ default: () => null }));

const UID = 'trip_ab12';
const CREATED = { status: 'created', uid: UID };
const no = (status: number, code: string, message: string) => jsonResponse({ detail: { code, message } }, status);

beforeEach(() => window.history.replaceState(null, '', '/c/t1'));
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

type Answer = () => Response | Promise<Response>;

async function card({ calendar = () => jsonResponse(CREATED), phone = () => new Response(null, { status: 204 }), read = () => jsonResponse(trip()) }: { calendar?: Answer; phone?: Answer; read?: Answer } = {}) {
  const backend = mockBackend({ 'POST /v1/trips/read': read, 'POST /v1/trips/calendar': calendar, 'POST /v1/trips/phone': phone });
  const view = render(<MessageTripCards trace={[tripStep()]} />);
  await screen.findByRole('button', { name: 'Metti in calendario' });
  return { ...view, asked: (path: string) => backend.requests.filter((r) => r.path === `/v1/trips/${path}`) };
}
const button = (name: string) => screen.getByRole('button', { name });

/** Una risposta che arriva quando lo dice il test. */
function later(answer: () => Response) {
  let arrive = () => {};
  const waiting = new Promise<Response>((resolve) => {
    arrive = () => resolve(answer());
  });
  return { answer: () => waiting, arrive: () => act(async () => arrive()) };
}

it('mette il viaggio in calendario una volta sola e poi porta all’evento', async () => {
  const slow = later(() => jsonResponse(CREATED));
  const { asked } = await card({ calendar: slow.answer });
  const put = button('Metti in calendario');
  put.focus();
  fireEvent.click(put);
  fireEvent.click(put);
  expect(put.textContent).toContain('Metto in calendario…');
  // Raggiungibile, non spento: chi usa la tastiera non perde il posto
  expect([put.getAttribute('aria-disabled'), (put as HTMLButtonElement).disabled]).toEqual(['true', false]);
  await slow.arrive();
  const link = await screen.findByRole('link', { name: 'Apri nel calendario' });
  expect(asked('calendar').map((r) => [r.method, r.body])).toEqual([['POST', { trip_id: TRIP_ID }]]);
  expect(document.activeElement).toBe(link);
  expect(link.getAttribute('href')).toBe(`/calendario?evento=${UID}`);
  expect(screen.getByRole('status').textContent).toBe('Viaggio messo in calendario.');
  expect(asked('phone')).toEqual([]);
  fireEvent.click(link);
  expect(window.location.pathname + window.location.search).toBe(`/calendario?evento=${UID}`);
});

it('il fuoco non si sposta a chi intanto è andato altrove', async () => {
  const slow = later(() => jsonResponse(CREATED));
  await card({ calendar: slow.answer });
  button('Metti in calendario').focus();
  fireEvent.click(button('Metti in calendario'));
  button('Manda sul telefono').focus();
  await slow.arrive();
  await screen.findByRole('link', { name: 'Apri nel calendario' });
  expect(document.activeElement).toBe(button('Manda sul telefono'));
});

it('manda il viaggio sul telefono e lo dice, senza un secondo invio', async () => {
  const slow = later(() => new Response(null, { status: 204 }));
  const { asked } = await card({ phone: slow.answer });
  const send = button('Manda sul telefono');
  fireEvent.click(send);
  fireEvent.click(send);
  expect(send.textContent).toContain('Invio…');
  await slow.arrive();
  await waitFor(() => expect(send.textContent).toContain('Inviato'));
  expect(send.getAttribute('aria-disabled')).toBe('true');
  fireEvent.click(send);
  expect(asked('phone').map((r) => r.body)).toEqual([{ trip_id: TRIP_ID }]);
  expect(screen.getByRole('status').textContent).toBe('Viaggio inviato sul telefono.');
  expect(asked('calendar')).toEqual([]);
});

it.each([
  ['calendar', 'Metti in calendario', 409, 'no_departure', 'Manca l’ora di partenza: scrivi in chat quando parti, poi riprova.'],
  ['phone', 'Manda sul telefono', 409, 'not_connected', 'Telegram non è collegato: si collega da Impostazioni > Canali.'],
] as const)('%s: ciò che manca si legge, senza errori rossi, e si può riprovare', async (what, name, status, code, why) => {
  let answers = 0;
  const { asked, container } = await card({ [what]: () => (answers++ ? what === 'phone' ? new Response(null, { status: 204 }) : jsonResponse(CREATED) : no(status, code, why)) });
  fireEvent.click(button(name));
  await screen.findByText(why);
  expect(screen.getByRole('status').textContent).toBe(why);
  expect(screen.queryByRole('alert')).toBeNull();
  expect(container.innerHTML).not.toMatch(/rose|red-/);
  fireEvent.click(button(name));
  await waitFor(() => expect(screen.queryByText(why)).toBeNull());
  expect(asked(what)).toHaveLength(2);
});

it('un guasto tecnico non mostra il suo testo', async () => {
  await card({ calendar: () => jsonResponse({ detail: 'Traceback: sqlite3' }, 500), phone: () => Promise.reject(new TypeError('Failed to fetch')) });
  fireEvent.click(button('Metti in calendario'));
  await screen.findByText('Non è riuscito: riprova tra poco.');
  fireEvent.click(button('Manda sul telefono'));
  await waitFor(() => expect(button('Manda sul telefono').hasAttribute('aria-disabled')).toBe(false));
  expect(screen.getByTestId('trip-card').textContent).not.toMatch(/Traceback|Failed|HTTP/);
});

it('se il viaggio cambia, i pulsanti tornano a valere e l’evento si aggiorna', async () => {
  let shown = trip();
  const { rerender } = await card({ read: () => jsonResponse(shown), calendar: () => jsonResponse(shown.title === 'Cambiato' ? { status: 'updated', uid: UID } : CREATED) });
  fireEvent.click(button('Metti in calendario'));
  await screen.findByRole('link', { name: 'Apri nel calendario' });
  fireEvent.click(button('Manda sul telefono'));
  await screen.findByRole('button', { name: 'Inviato' });
  shown = trip({ title: 'Cambiato', stops: [stop('Borgofinto'), stop('Casale')] });
  // Una risposta più in basso mostra lo stesso viaggio, cambiato
  rerender(<><MessageTripCards trace={[tripStep()]} /><MessageTripCards trace={[tripStep(TRIP_ID, {}, 'horizon__trip_update')]} /></>);
  const again = await screen.findByRole('button', { name: 'Aggiorna il calendario' });
  expect(screen.queryByRole('button', { name: 'Inviato' })).toBeNull();
  fireEvent.click(again);
  await screen.findByText('Evento del calendario aggiornato.');
});

it('senza il viaggio non c’è niente da mandare', async () => {
  mockBackend({ 'POST /v1/trips/read': () => no(502, 'unavailable', 'no') });
  render(<MessageTripCards trace={[tripStep()]} />);
  await screen.findByText('Il viaggio non si può leggere adesso: riprova più tardi.');
  expect(screen.queryByRole('button')).toBeNull();
  expect(screen.getByRole('link', { name: 'Apri in Horizon' })).toBeTruthy();
});

it('i pulsanti hanno un’altezza comoda e vanno a capo su uno schermo stretto', async () => {
  await card();
  for (const name of ['Metti in calendario', 'Manda sul telefono']) expect(button(name).className).toContain('min-h-10');
  expect(button('Metti in calendario').parentElement!.className).toContain('flex-wrap');
});
