import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { CalendarLabel } from '../../../api/calendar';
import { jsonResponse, mockBackend } from '../../../test/backend';
import { LabelsTab } from './LabelsTab';

const labels: CalendarLabel[] = [
  { id: 'lbl-1', name: 'Lavoro teatro', color: '#f97316', event_count: 3 },
  { id: 'lbl-2', name: 'Palestra', color: '#16a34a', event_count: 0 },
];

const setup = (routes: Parameters<typeof mockBackend>[0] = {}) => {
  const backend = mockBackend({
    'POST /v1/calendar/labels': () => jsonResponse({ id: 'lbl-3', name: 'Famiglia', color: '#ec4899' }, 201),
    'PUT /v1/calendar/labels/lbl-1': () => jsonResponse({ ...labels[0], name: 'Teatro' }),
    'DELETE /v1/calendar/labels/lbl-1': () => new Response(null, { status: 204 }),
    ...routes,
  });
  const notify = vi.fn();
  const onChanged = vi.fn();
  render(<LabelsTab labels={labels} notify={notify} onChanged={onChanged} />);
  return { ...backend, notify, onChanged };
};

describe('LabelsTab', () => {
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it('elenca le etichette col colore e il numero di eventi', () => {
    setup();
    const list = screen.getByRole('list', { name: 'Etichette' });
    expect(within(list).getAllByRole('listitem')).toHaveLength(2);
    expect(within(list).getByText('Lavoro teatro')).toBeTruthy();
    expect(within(list).getByText('3 eventi')).toBeTruthy();
    expect(within(list).getByText('0 eventi')).toBeTruthy();
  });

  it('aggiunge un\'etichetta con un colore della tavolozza, e solo della tavolozza', async () => {
    const { requests, onChanged } = setup();
    // Nessun selettore libero: solo i dieci colori
    expect(document.querySelector('input[type="color"]')).toBeNull();
    expect(screen.getAllByRole('button', { name: /^Colore / })).toHaveLength(10);

    fireEvent.change(screen.getByLabelText('Nuova etichetta'), { target: { value: ' Famiglia ' } });
    fireEvent.click(screen.getByRole('button', { name: 'Colore Rosa' }));
    fireEvent.click(screen.getByRole('button', { name: 'Aggiungi etichetta' }));
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
    expect(requests.find((r) => r.method === 'POST')!.body).toEqual({ name: 'Famiglia', color: '#ec4899' });
  });

  it('rifiuta nome vuoto o già usato (senza maiuscole) prima di chiamare il backend', () => {
    const { requests, notify } = setup();
    fireEvent.click(screen.getByRole('button', { name: 'Aggiungi etichetta' }));
    expect(notify).toHaveBeenLastCalledWith('error', "Specifica un nome per l'etichetta.");
    fireEvent.change(screen.getByLabelText('Nuova etichetta'), { target: { value: 'PALESTRA' } });
    fireEvent.click(screen.getByRole('button', { name: 'Aggiungi etichetta' }));
    expect(notify).toHaveBeenLastCalledWith('error', "Esiste già un'etichetta 'PALESTRA'.");
    expect(requests).toEqual([]);
  });

  it('rinomina e ricolora in linea', async () => {
    const { requests, onChanged } = setup();
    fireEvent.click(screen.getByRole('button', { name: "Modifica l'etichetta Lavoro teatro" }));
    fireEvent.change(screen.getByLabelText("Nome dell'etichetta Lavoro teatro"), { target: { value: 'Teatro' } });
    // Il selettore del colore dell'etichetta in modifica, non quello del modulo di aggiunta
    const list = screen.getByRole('list', { name: 'Etichette' });
    fireEvent.click(within(list).getByRole('button', { name: 'Colore Blu' }));
    fireEvent.click(within(list).getByRole('button', { name: 'Salva modifiche' }));
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
    expect(requests.find((r) => r.method === 'PUT')!.body).toEqual({ name: 'Teatro', color: '#3b82f6' });
  });

  it('elimina solo dopo la conferma, che dice quanti eventi restano', async () => {
    const { requests, onChanged } = setup();
    fireEvent.click(screen.getByRole('button', { name: "Elimina l'etichetta Lavoro teatro" }));
    const dialog = screen.getByRole('alertdialog');
    expect(dialog.textContent).toContain("Eliminare l'etichetta 'Lavoro teatro'?");
    expect(dialog.textContent).toContain('(3) restano');
    // Annulla: nessuna richiesta
    fireEvent.click(within(dialog).getByRole('button', { name: /Annulla/ }));
    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull());
    expect(requests).toEqual([]);

    fireEvent.click(screen.getByRole('button', { name: "Elimina l'etichetta Lavoro teatro" }));
    fireEvent.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Elimina' }));
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
    expect(requests.map((r) => `${r.method} ${r.path}`)).toEqual(['DELETE /v1/calendar/labels/lbl-1']);
  });
});
