// «Dispositivi»: il registro e la chiave, che si vede una volta sola e non resta da nessuna parte.
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { deviceAddresses, type Device } from '../../../api/devices';
import { jsonResponse, mockBackend } from '../../../test/backend';
import { relativeTime } from '../../../utils/relativeTime';
import { DevicesTab } from './DevicesTab';

const KEY = 'chiave-finta-da-mostrare-una-volta';

const device: Device = {
  id: 'dev_1', name: 'Altoparlante finto', room: 'Cucina', kind: 'speaker', inputs: ['audio'], outputs: ['audio'],
  clearance: 'internal', enabled: true, created_at: '2026-12-01T10:00:00+00:00', last_seen: null,
};

const writeText = vi.fn();

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  writeText.mockReset().mockResolvedValue(undefined);
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function setup(devices: Device[] = [device]) {
  const backend = mockBackend({
    'GET /v1/devices': () => jsonResponse(devices),
    'POST /v1/devices': () => jsonResponse({ device: { ...device, id: 'dev_2', name: 'Orologio' }, key: KEY }, 201),
    'PATCH /v1/devices/dev_1': () => jsonResponse(device),
    'DELETE /v1/devices/dev_1': () => new Response(null, { status: 204 }),
    'POST /v1/devices/dev_1/key': () => jsonResponse({ device, key: KEY }),
  });
  render(<DevicesTab />);
  const sent = (method: string) => backend.requests.filter((r) => r.method === method);
  return { ...backend, sent };
}

const loaded = () => screen.findByTestId('device-dev_1');
const field = (name: string) => screen.getByLabelText(name) as HTMLInputElement;
const confirmWith = async (name: string) => fireEvent.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name }));

/** Dopo la chiusura la chiave non è nella pagina, nella memoria del browser, nell'indirizzo o nei registri. */
function expectForgotten(logs: ReturnType<typeof vi.spyOn>[]) {
  expect(document.body.innerHTML).not.toContain(KEY);
  expect([...document.querySelectorAll('input, textarea')].map((e) => (e as HTMLInputElement).value).join()).not.toContain(KEY);
  expect(JSON.stringify({ ...localStorage }) + JSON.stringify({ ...sessionStorage })).not.toContain(KEY);
  expect(window.location.href).not.toContain(KEY);
  expect(JSON.stringify(logs.flatMap((l) => l.mock.calls))).not.toContain(KEY);
}

const spyLogs = () => (['log', 'info', 'warn', 'error', 'debug'] as const).map((m) => vi.spyOn(console, m));

describe('elenco', () => {
  it('nome, stanza, tipo, cosa può dire e quando si è visto', async () => {
    setup([device, { ...device, id: 'dev_3', name: 'Occhiali', room: '', kind: 'glasses', clearance: 'private', enabled: false, last_seen: new Date(Date.now() - 3 * 60_000).toISOString() }]);
    const first = (await loaded()).textContent;
    expect(first).toContain('Cucina · Altoparlante');
    expect(first).toContain('anche informazioni di casa (interne)');
    expect(first).toContain('Non si è ancora collegato');
    const second = screen.getByTestId('device-dev_3').textContent;
    expect(second).toContain("Visto l'ultima volta 3 minuti fa");
    expect(second).toContain('spento');
  });

  it('l\'interruttore cambia solo «enabled»', async () => {
    const { sent } = setup();
    await loaded();
    fireEvent.click(screen.getByRole('checkbox', { name: 'Acceso: Altoparlante finto' }));
    await waitFor(() => expect(sent('PATCH')[0]?.body).toEqual({ enabled: false }));
  });

  it('la modifica manda solo i campi cambiati, e il tipo non riscrive il resto', async () => {
    const { sent } = setup();
    await loaded();
    fireEvent.click(screen.getByRole('button', { name: 'Modifica Altoparlante finto' }));
    expect(screen.getByText(/Fin dove possono arrivare le informazioni dette ad alta voce/)).toBeTruthy();
    fireEvent.change(field('Stanza (facoltativa)'), { target: { value: 'Studio' } });
    fireEvent.change(field('Tipo'), { target: { value: 'phone' } });
    expect(field('Cosa può dire').value).toBe('internal');
    fireEvent.click(screen.getByRole('button', { name: 'Salva' }));
    await waitFor(() => expect(sent('PATCH')[0]?.body).toEqual({ room: 'Studio', kind: 'phone' }));
  });

  it('eliminare chiede prima e dice cosa succede', async () => {
    const { sent } = setup();
    await loaded();
    fireEvent.click(screen.getByRole('button', { name: 'Elimina Altoparlante finto' }));
    expect((await screen.findByRole('alertdialog')).textContent).toContain('La chiamata in corso si chiude e la sua chiave smette di funzionare');
    await confirmWith('Annulla');
    expect(sent('DELETE')).toHaveLength(0);
    fireEvent.click(screen.getByRole('button', { name: 'Elimina Altoparlante finto' }));
    await confirmWith('Elimina');
    await waitFor(() => expect(sent('DELETE')).toHaveLength(1));
  });
});

describe('chiave', () => {
  it('creando un dispositivo si vede una volta, con gli indirizzi, e chiudendo sparisce', async () => {
    const logs = spyLogs();
    const { sent } = setup();
    await loaded();
    fireEvent.click(screen.getByRole('button', { name: 'Aggiungi un dispositivo' }));
    fireEvent.change(field('Nome'), { target: { value: 'Orologio' } });
    fireEvent.change(field('Tipo'), { target: { value: 'wearable' } });
    expect(field('Cosa può dire').value).toBe('private');
    fireEvent.click(screen.getByRole('button', { name: 'Aggiungi' }));
    const dialog = await screen.findByRole('dialog', { name: 'Chiave di «Orologio»' });
    expect(sent('POST')[0].body).toEqual({ name: 'Orologio', room: '', kind: 'wearable', enabled: true, inputs: ['audio'], outputs: ['audio', 'screen'], clearance: 'private' });
    expect(within(dialog).getByTestId('device-key').textContent).toBe(KEY);
    expect(dialog.textContent).toContain('non verrà mostrata di nuovo');
    expect(dialog.textContent).toContain(`ws://${window.location.host}/v1/devices/call`);
    expect(dialog.textContent).toContain(`${window.location.origin}/v1/devices/message`);
    fireEvent.click(within(dialog).getByRole('button', { name: 'Copia' }));
    await within(dialog).findByRole('button', { name: 'Copiata' });
    expect(writeText).toHaveBeenCalledWith(KEY);
    // Un tocco fuori o Esc per sbaglio non la perdono
    fireEvent.click(dialog.parentElement!);
    fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
    expect(screen.getByRole('dialog')).toBeTruthy();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Ho salvato la chiave' }));
    expect(screen.queryByRole('dialog')).toBeNull();
    expectForgotten(logs);
  });

  it('«Nuova chiave» chiede prima; dopo la mostra una volta sola', async () => {
    const logs = spyLogs();
    const { sent } = setup();
    await loaded();
    fireEvent.click(screen.getByRole('button', { name: 'Nuova chiave per Altoparlante finto' }));
    expect((await screen.findByRole('alertdialog')).textContent).toContain('la chiave di prima smette di funzionare');
    await confirmWith('Annulla');
    expect(sent('POST')).toHaveLength(0);
    fireEvent.click(screen.getByRole('button', { name: 'Nuova chiave per Altoparlante finto' }));
    await confirmWith('Crea la nuova chiave');
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByTestId('device-key').textContent).toBe(KEY);
    fireEvent.click(within(dialog).getByRole('button', { name: 'Ho salvato la chiave' }));
    expectForgotten(logs);
  });
});

describe('funzioni', () => {
  it('gli indirizzi seguono quello dell\'app, cifrati se lo è', () => {
    expect(deviceAddresses({ protocol: 'https:', host: 'app.example.test' })).toEqual({
      call: 'wss://app.example.test/v1/devices/call',
      message: 'https://app.example.test/v1/devices/message',
    });
  });

  it('tempo passato a parole; un orologio indietro non dice «tra»', () => {
    const now = new Date('2026-12-10T12:00:00Z');
    expect(relativeTime('2026-12-10T11:59:40Z', now)).toBe('adesso');
    expect(relativeTime('2026-12-10T13:00:00Z', now)).toBe('adesso');
    expect(relativeTime('2026-12-10T10:00:00Z', now)).toBe('2 ore fa');
    expect(relativeTime('2026-12-09T11:00:00Z', now)).toBe('ieri');
    expect(relativeTime('boh', now)).toBeNull();
  });
});
