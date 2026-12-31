import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { FormattedMessage } from '../../api/chat';
import type { Trip } from '../../api/trips';
import { jsonResponse, mockBackend } from '../../test/backend';
import { FakeMap } from '../../test/maplibre';
import { stop, trip, TRIP_ID, tripStep } from '../../test/trips';
import { ThemeProvider } from '../../theme/ThemeContext';
import { Chat } from './Chat';
import { ChatMessage, type MessageActions } from './ChatMessage';
import { MessageTripCards } from './TripCards';
// I pezzi caricati a parte si importano qui: la loro prima trasformazione, lenta sotto carico, non conta nelle attese
import './TripCard';
import './TripMap';

vi.mock('maplibre-gl', async () => (await import('../../test/maplibre')).fakeMaplibre);
vi.mock('../tasks/TasksButton', () => ({ TasksButton: () => null }));
vi.mock('../projects/ProjectThreadLabel', () => ({ ProjectThreadLabel: () => null }));

const OTHER = 'fedcba9876543210';

beforeEach(() => {
  FakeMap.made = [];
  FakeMap.broken = false;
  Element.prototype.scrollIntoView = vi.fn();
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

/** Il backend finto: ogni id risponde con il viaggio di `trips`, o con l'errore dato. */
function backend(answer: () => Response = () => jsonResponse(trip())) {
  return mockBackend({}, [[/^\/v1\/trips\//, answer]]);
}
const refusal = (status: number, code: string) => () => jsonResponse({ detail: { code, message: 'no' } }, status);

const card = () => screen.findByTestId('trip-card');
const link = () => screen.queryByRole('link', { name: 'Apri in Horizon' });
const theMap = async () => {
  await waitFor(() => expect(FakeMap.made).toHaveLength(1));
  return FakeMap.made[0];
};
/** Lascia arrivare i pezzi caricati a parte, se qualcuno li avesse chiesti. */
const settle = () => act(() => new Promise<void>((resolve) => setTimeout(resolve, 30)));

describe('la scheda di un viaggio', () => {
  it('titolo, durata, distanza e modo, le tappe con gli orari, i tempi senza traffico e il link', async () => {
    const { requests } = backend(() => jsonResponse(trip({ stopped_seconds: 1200, late: true, reordered: true })));
    render(<MessageTripCards trace={[tripStep()]} />);
    await screen.findByText('Tempi senza il traffico.');
    const section = screen.getByRole('region', { name: 'Borgofinto → Valcerta' });
    expect(section.textContent).toContain('1 h 5 min · 84 km in auto · 1 h 25 min con le soste');
    expect(section.textContent).toContain("Partendo a quell'ora arrivi dopo l'orario che hai chiesto.");
    expect(section.textContent).toContain("Le tappe sono nell'ordine più veloce.");
    const stops = within(within(section).getByRole('list', { name: 'Tappe' })).getAllByRole('listitem');
    expect(stops.map((s) => s.textContent)).toEqual(['ABorgofintoVia delle Provepartenza 09:30', 'BValcertaarrivo 10:35']);
    expect(link()!.getAttribute('href')).toBe(`https://mappe.example.test/t/${TRIP_ID}`);
    expect(link()!.getAttribute('target')).toBe('_blank');
    expect(link()!.getAttribute('rel')).toBe('noopener noreferrer');
    expect(link()!.className).toContain('min-h-10');
    // L'id sta nel corpo: gli indirizzi finiscono nei log
    expect(requests.map((r) => [r.method, r.path, r.body])).toEqual([['POST', '/v1/trips/read', { trip_id: TRIP_ID }]]);
  });

  it('le soste trovate da Horizon, con l\'orario, e dove non ne ha trovate', async () => {
    const stops = [stop('A-ville'), stop('Area Finta', { minutes: 15, rest: true, hours: 'aperto' }), stop('Tappa', { minutes: 30, hours: 'mai' }), stop('Casale')];
    backend(() => jsonResponse(trip({ stops, break_notes: ['Non ho trovato dove fermarsi dopo circa 2 h di guida.'] })));
    render(<MessageTripCards trace={[tripStep()]} />);
    await screen.findByText('Non ho trovato dove fermarsi dopo circa 2 h di guida.');
    const text = screen.getAllByRole('listitem').map((s) => s.textContent);
    expect(text[1]).toContain('sosta trovata da Horizon, 15 min · aperto');
    expect(text[2]).toContain('sosta di 30 min');
    expect(text[2]).not.toContain('mai');
  });

  it('la mappa: stile del backend, due dita per muoverla con i testi in italiano, percorso a colori e segnaposti', async () => {
    const stops = [stop('A-ville'), stop('Borgo', { lon: 11.2, seconds: 60, meters: 900, line: [[11, 45], [11.2, 45]] }), stop('Casale', { lon: 11.4, seconds: 60, meters: 900, line: [[11.2, 45], [11.4, 45]] })];
    backend(() => jsonResponse(trip({ stops, attribution: '© <img src=x onerror=alert(1)>' })));
    render(<MessageTripCards trace={[tripStep()]} />);
    const map = await theMap();
    expect(map.options.style).toBe('https://tiles.example.test/styles/chiara');
    expect(map.options.cooperativeGestures).toBe(true);
    expect(map.options.locale['CooperativeGesturesHandler.MobileHelpText']).toBe('Usa due dita per muovere la mappa');
    expect(map.options.locale['Map.Title']).toBe('Mappa del viaggio');
    expect(map.rotation).toBe(false);
    // Attribuzione sempre aperta, e solo testo
    expect(map.options.attributionControl).toEqual({ compact: false });
    expect(screen.getByText('Strade: © <img src=x onerror=alert(1)>')).toBeTruthy();
    expect(map.options.container.className).toContain('h-60 w-full');
    expect(screen.getByRole('group', { name: 'Mappa: Borgofinto → Valcerta' })).toBeTruthy();
    expect(map.options.bounds.points).toContainEqual([11.4, 45]);

    act(() => map.fire('style.load'));
    const legs = map.sources.trip.data.features;
    expect(legs.map((f: any) => f.geometry.coordinates)).toEqual([[[11, 45], [11.2, 45]], [[11.2, 45], [11.4, 45]]]);
    expect(new Set(legs.map((f: any) => f.properties.color)).size).toBe(2);
    expect(map.layers.map((l) => l.id)).toEqual(['trip-edge', 'trip']);
    expect(map.markers.map((m) => m.element.textContent)).toEqual(['A', '1', 'B']);
    expect(map.markers.map((m) => m.lngLat)).toEqual([[11, 45], [11.2, 45], [11.4, 45]]);
    expect(map.markers[1].element.getAttribute('aria-label')).toBe('1: Borgo');
  });

  it('i nomi dei luoghi restano testo, mai HTML, anche sulla mappa', async () => {
    const bad = '<img src=x onerror=alert(1)><b>forte</b>';
    backend(() => jsonResponse(trip({ title: bad, stops: [stop(bad, { detail: bad, unsure: bad }), stop('Valcerta')] })));
    render(<MessageTripCards trace={[tripStep()]} />);
    const map = await theMap();
    const section = await card();
    expect(section.querySelector('img, b')).toBeNull();
    expect(section.textContent).toContain(bad);
    expect(map.markers[0].element.children).toHaveLength(0);
    expect(map.markers[0].element.title).toBe(bad);
  });

  it('da cinque tappe in su parte chiusa, con le tappe da controllare sempre in vista', async () => {
    const stops = [stop('Partenza'), stop('Uno'), stop('Due', { unsure: 'ce n’è un altro', minutes: 30 }), stop('Tre'), stop('Arrivo')];
    backend(() => jsonResponse(trip({ stops })));
    render(<MessageTripCards trace={[tripStep()]} />);
    const open = await screen.findByRole('button', { name: 'Mostra tutte le tappe' });
    const names = () => screen.getAllByRole('listitem').map((s) => s.textContent);
    expect(names()).toHaveLength(3);
    expect(names()[1]).toBe('2Duesosta di 30 minControlla che sia il posto giusto: ce n’è un altro.');
    expect(open.getAttribute('aria-expanded')).toBe('false');
    expect(open.className).toContain('min-h-10');
    fireEvent.click(open);
    expect(names()).toHaveLength(5);
    expect(screen.getByRole('button', { name: 'Mostra meno' }).getAttribute('aria-expanded')).toBe('true');
  });

  it('il tratto dal punto precedente si scrive solo se quel punto si vede', async () => {
    const leg = { seconds: 600, meters: 5000 };
    const stops = [stop('Partenza'), stop('Uno', { ...leg, unsure: 'ce n’è un altro' }), stop('Due', leg), stop('Tre', leg), stop('Arrivo', leg)];
    backend(() => jsonResponse(trip({ stops })));
    render(<MessageTripCards trace={[tripStep()]} />);
    const open = await screen.findByRole('button', { name: 'Mostra tutte le tappe' });
    const withLeg = () => screen.getAllByRole('listitem').map((s) => s.textContent!.includes('10 min · 5 km'));
    // Partenza, Uno (da controllare), Arrivo: davanti all'arrivo la tappa è nascosta
    expect(withLeg()).toEqual([false, true, false]);
    fireEvent.click(open);
    expect(withLeg()).toEqual([false, true, true, true, true]);
  });

  it('con quattro tappe si vedono tutte, e non c’è niente da aprire', async () => {
    backend(() => jsonResponse(trip({ stops: ['Uno', 'Due', 'Tre', 'Quattro'].map((n) => stop(n)) })));
    render(<MessageTripCards trace={[tripStep()]} />);
    await waitFor(() => expect(screen.getAllByRole('listitem')).toHaveLength(4));
    expect(screen.queryByRole('button', { name: 'Mostra tutte le tappe' })).toBeNull();
  });

  it('mostra il viaggio com’è adesso, non com’era nella risposta', async () => {
    backend(() => jsonResponse(trip({ title: 'Borgofinto → Altrove' })));
    render(<MessageTripCards trace={[tripStep()]} />);
    await screen.findByRole('region', { name: 'Borgofinto → Altrove' });
    expect(screen.queryByText('Titolo del turno')).toBeNull();
  });

  it('cambiato da una risposta dopo, si aggiorna anche la scheda più in alto; lo stesso viaggio non ridisegna la mappa', async () => {
    let now: Trip = trip();
    backend(() => jsonResponse(now));
    const first = <MessageTripCards key="1" trace={[tripStep()]} />;
    const { rerender } = render(<div>{first}</div>);
    await theMap();

    // Una seconda scheda dello stesso viaggio, senza cambiamenti: la prima mappa resta
    rerender(<div>{first}<MessageTripCards key="2" trace={[tripStep(TRIP_ID, {}, 'horizon__trip_get')]} /></div>);
    await waitFor(() => expect(FakeMap.made).toHaveLength(2));
    await settle();
    expect(FakeMap.made.map((m) => m.removed)).toEqual([false, false]);

    now = trip({ title: 'Borgofinto → Valnuova' });
    rerender(<div>{first}<MessageTripCards key="3" trace={[tripStep(TRIP_ID, {}, 'horizon__trip_update')]} /></div>);
    await waitFor(() => expect(screen.getAllByRole('region', { name: 'Borgofinto → Valnuova' })).toHaveLength(2));
    expect(FakeMap.made[0].removed).toBe(true);
  });

  it('un Horizon che poi non risponde non cancella il viaggio già letto', async () => {
    let down = false;
    backend(() => (down ? refusal(502, 'unavailable')() : jsonResponse(trip())));
    const first = <MessageTripCards key="1" trace={[tripStep()]} />;
    const { rerender } = render(<div>{first}</div>);
    await screen.findByText('Tempi senza il traffico.');
    down = true;
    rerender(<div>{first}<MessageTripCards key="2" trace={[tripStep()]} /></div>);
    await screen.findByText('Il viaggio non si può leggere adesso: riprova più tardi.');
    expect(screen.getAllByText('Tempi senza il traffico.')).toHaveLength(1);
  });

  it('eliminato: lo dice, senza link né mappa', async () => {
    backend(refusal(404, 'not_found'));
    render(<MessageTripCards trace={[tripStep()]} />);
    await screen.findByText('Questo viaggio è stato eliminato.');
    await settle();
    expect(link()).toBeNull();
    expect(screen.queryByRole('list')).toBeNull();
    expect(FakeMap.made).toHaveLength(0);
  });

  it('servizio non configurato: resta solo il testo, senza mappa né avvisi', async () => {
    backend(refusal(404, 'not_configured'));
    render(<MessageTripCards trace={[tripStep()]} />);
    await screen.findByRole('region', { name: 'Titolo del turno' });
    await waitFor(() => expect(screen.queryByText('Leggo il viaggio…')).toBeNull());
    await settle();
    expect((await card()).textContent).toBe('Titolo del turno Apri in Horizon');
    expect(FakeMap.made).toHaveLength(0);
  });

  it('servizio spento: lo dice senza errori rossi, e il link resta', async () => {
    backend(refusal(502, 'unavailable'));
    render(<MessageTripCards trace={[tripStep()]} />);
    await screen.findByText('Il viaggio non si può leggere adesso: riprova più tardi.');
    expect(screen.queryByRole('alert')).toBeNull();
    expect((await card()).innerHTML).not.toContain('rose');
    expect(link()).toBeTruthy();
    expect(FakeMap.made).toHaveLength(0);
  });

  it('un link che non è di una pagina non si mostra', async () => {
    backend();
    render(<MessageTripCards trace={[tripStep(TRIP_ID, { map_url: 'javascript:alert(1)' })]} />);
    await screen.findByText('Tempi senza il traffico.');
    expect(link()).toBeNull();
    expect((await card()).querySelector('a')).toBeNull();
  });

  it('lo stesso viaggio dà una scheda sola, e al massimo le ultime tre', async () => {
    const { requests } = backend();
    const ids = ['1111111111111111', '2222222222222222', '3333333333333333', '4444444444444444'];
    render(<MessageTripCards trace={[...ids.map((id) => tripStep(id)), tripStep(ids[3], {}, 'horizon__trip_update')]} />);
    await waitFor(() => expect(screen.getAllByTestId('trip-card')).toHaveLength(3));
    await settle();
    expect(requests.map((r) => r.body.trip_id)).toEqual(ids.slice(1));
  });

  it('in incognito la mappa non parte da sola: la si chiede', async () => {
    backend();
    render(<MessageTripCards trace={[tripStep()]} incognito />);
    const show = await screen.findByRole('button', { name: 'Mostra la mappa' });
    expect(screen.getByText(/In incognito la mappa non parte da sola: lo sfondo arriva da un server esterno/)).toBeTruthy();
    expect(screen.getAllByRole('listitem')).toHaveLength(2);
    expect(show.className).toContain('min-h-10');
    await settle();
    expect(FakeMap.made).toHaveLength(0);
    fireEvent.click(show);
    await theMap();
    expect(screen.queryByRole('button', { name: 'Mostra la mappa' })).toBeNull();
  });

  const noMap = 'Qui la mappa non si vede. Le tappe sono nell\'elenco.';

  it('senza WebGL restano le tappe, senza errori rossi', async () => {
    FakeMap.broken = true;
    backend();
    render(<MessageTripCards trace={[tripStep()]} />);
    await screen.findByText(noMap);
    expect(screen.getAllByRole('listitem')).toHaveLength(2);
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('se lo sfondo non arriva restano le tappe; un riquadro mancante dopo non toglie la mappa', async () => {
    backend();
    render(<MessageTripCards trace={[tripStep()]} />);
    const map = await theMap();
    act(() => map.fire('error'));
    await screen.findByText(noMap);
    expect(map.removed).toBe(true);
    expect(screen.getAllByRole('listitem')).toHaveLength(2);
    cleanup();

    FakeMap.made = [];
    render(<MessageTripCards trace={[tripStep(OTHER)]} />);
    const second = await theMap();
    act(() => second.fire('style.load'));
    act(() => second.fire('error'));
    expect(screen.queryByText(noMap)).toBeNull();
    expect(second.removed).toBe(false);
  });

  it('uno sfondo che non risponde si aspetta quindici secondi, non per sempre', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    backend();
    render(<MessageTripCards trace={[tripStep()]} />);
    await theMap();
    await act(() => vi.advanceTimersByTimeAsync(14_000));
    expect(screen.queryByText(noMap)).toBeNull();
    await act(() => vi.advanceTimersByTimeAsync(1_500));
    expect(screen.getByText(noMap)).toBeTruthy();
  });

  it('senza stile (vuoto) non si disegna nulla', async () => {
    backend(() => jsonResponse(trip({ map_style: '' })));
    render(<MessageTripCards trace={[tripStep()]} />);
    await screen.findByText('Tempi senza il traffico.');
    await settle();
    expect(FakeMap.made).toHaveLength(0);
  });
});

const message = (more: Partial<FormattedMessage> = {}): FormattedMessage => ({
  id: 'a1', sender: 'assistant', content: 'Ci vuole circa un’ora.', timestamp: '10:00', execution_trace: [tripStep()], ...more,
});
const actions: MessageActions = { onExecutePlan: () => {}, onOpenImage: () => {} };
const chatMessage = (msg: FormattedMessage, more: Partial<MessageActions> = {}, isLoading = false) => (
  <ChatMessage message={msg} isLast isLoading={isLoading} isPaused={false} actions={{ ...actions, ...more }} models={{} as any} editDefaults={{ mode: 'auto', model: null }} />
);

describe('la scheda nella chat', () => {
  it('sta sotto la risposta; una risposta senza viaggi non chiede niente', async () => {
    const { requests } = backend();
    const { rerender } = render(chatMessage(message({ execution_trace: [{ tool_name: 'horizon__places_search', result: { places: [] } } as any] })));
    await settle();
    expect(screen.queryByTestId('trip-card')).toBeNull();
    expect(requests.filter((r) => r.path.startsWith('/v1/trips'))).toEqual([]);
    rerender(chatMessage(message()));
    await screen.findByText('Tempi senza il traffico.');
  });

  it('in incognito lo sa dalle azioni del messaggio', async () => {
    backend();
    render(chatMessage(message(), { incognito: true }));
    await screen.findByRole('button', { name: 'Mostra la mappa' });
    expect(FakeMap.made).toHaveLength(0);
  });

  it('c’è anche sotto una richiesta di conferma, per ciò che il turno aveva già fatto', async () => {
    backend();
    const waiting = message({
      content: 'Confermi?', approval_required: true, request_id: 'r1', question: 'Spengo il contenitore di prova?',
      execution_trace: [tripStep(), { tool_name: 'lab__stop_container', args: {}, approval_required: true, request_id: 'r1' } as any],
    });
    render(chatMessage(waiting, { incognito: true }));
    await screen.findByRole('button', { name: 'Mostra la mappa' });
  });

  it.each([
    [true, 'in incognito la mappa aspetta'],
    [false, 'fuori dall’incognito parte da sola'],
  ])('la chat dice alle schede se è in incognito (%s): %s', async (incognitoThread) => {
    mockBackend({ 'GET /v1/models': () => jsonResponse({ providers: [], default: null }) }, [
      [/^\/v1\/trips\//, () => jsonResponse(trip())],
    ]);
    vi.spyOn(console, 'warn').mockImplementation(() => {});
    render(
      <ThemeProvider>
        <Chat currentThreadId="t1" incognitoThread={incognitoThread} messages={[message()]} onSendMessage={async () => {}} isLoading={false} error={null} onClearError={() => {}} />
      </ThemeProvider>,
    );
    await screen.findByText('Tempi senza il traffico.');
    if (incognitoThread) {
      expect(screen.getByRole('button', { name: 'Mostra la mappa' })).toBeTruthy();
      await settle();
      expect(FakeMap.made).toHaveLength(0);
    } else {
      await theMap();
      expect(screen.queryByRole('button', { name: 'Mostra la mappa' })).toBeNull();
    }
  });
});
