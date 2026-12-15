import { describe, expect, it } from 'vitest';
import { compact, containerStatus, getEvent, listContainers, listEvents, listLabels } from '../test/toolResults';
import { baseToolName, labelColorsFromTrace, toolCards } from './toolCards';

const calendar = (trace: Parameters<typeof toolCards>[0]) => {
  const card = toolCards(trace).find((c) => c.data.kind === 'calendar');
  return card?.data.kind === 'calendar' ? card.data : undefined;
};
const containers = (trace: Parameters<typeof toolCards>[0]) => {
  const card = toolCards(trace).find((c) => c.data.kind === 'containers');
  return card?.data.kind === 'containers' ? card.data : undefined;
};

describe('schede: eventi del calendario', () => {
  it('legge calendar_list_events: giorno, orari, luogo, etichetta, ordinati', () => {
    const data = calendar([
      listEvents(
        [
          compact(2, { start: '2026-12-21T09:00:00', end: '2026-12-21T10:30:00', location: 'Sala', label: 'Assenze' }),
          compact(1, { start: '2026-12-20T18:00:00', end: '2026-12-20T19:00:00' }),
          compact(3, { start: '2026-12-20T08:00:00', end: '2026-12-20T09:00:00', status: 'cancelled', recurring: true }),
        ],
        { total: 12 },
      ),
    ])!;
    expect(data.total).toBe(12);
    expect(data.events.map((e) => [e.uid, e.day, e.start, e.end])).toEqual([
      ['uid-3', '2026-12-20', '08:00', '09:00'],
      ['uid-1', '2026-12-20', '18:00', '19:00'],
      ['uid-2', '2026-12-21', '09:00', '10:30'],
    ]);
    expect(data.events[2]).toMatchObject({ location: 'Sala', labelName: 'Assenze', title: 'Evento 2', cancelled: false });
    expect(data.events[0].cancelled).toBe(true);
  });

  it('un evento di tutto il giorno non ha orari; senza titolo prende un segnaposto', () => {
    const [event] = calendar([listEvents([compact(1, { all_day: true, start: '2026-12-24', end: '2026-12-25', summary: null })])])!.events;
    expect(event).toMatchObject({ allDay: true, day: '2026-12-24', title: '(senza titolo)' });
    expect(event.start).toBeUndefined();
    expect(event.end).toBeUndefined();
  });

  it('legge calendar_get_event, con il colore dell\'etichetta', () => {
    const data = calendar([getEvent])!;
    expect(data.events).toEqual([
      {
        uid: 'ev-9', title: 'Prova generale', day: '2026-12-22', start: '20:30', end: '23:00', allDay: false, location: 'Teatro comunale',
        labelName: 'Maschera', labelColor: '#a855f7', cancelled: false,
      },
    ]);
  });

  it('i colori delle etichette di un calendar_list_labels: chiave della tavolozza → colore', () => {
    expect(labelColorsFromTrace([listLabels])).toEqual({ assenze: '#dc2626', maschera: '#a855f7' });
    expect(labelColorsFromTrace([{ ...listLabels, error: 'x' }, { tool_name: 'altro', result: {} }])).toEqual({});
  });
});

describe('schede: container', () => {
  it('legge list_containers (array dentro `content`, nome con prefisso del server), in ordine di vmid', () => {
    const data = containers([listContainers()])!;
    expect(data.guests.map((g) => [g.vmid, g.name, g.status])).toEqual([
      ['103', 'pihole', 'running'],
      ['122', 'nextcloud', 'running'],
      ['123', 'nextcloud-test', 'stopped'],
    ]);
    expect(data.guests[1]).toMatchObject({ mem: 3758096384, maxmem: 4294967296 });
    // La CPU di un container fermo non si mostra, e la lista non la porta
    expect(data.guests[2].cpuPct).toBeUndefined();
  });

  it('legge get_container_status: CPU in percentuale, RAM e disco', () => {
    const [guest] = containers([containerStatus])!.guests;
    expect(guest).toMatchObject({ vmid: '122', name: 'nextcloud', cpuPct: 7.1, maxdisk: 21474836480, disk: 5368709120 });
  });

  it('funziona anche senza prefisso e con un array già decodificato', () => {
    expect(containers([listContainers(undefined, 'list_containers')])!.guests).toHaveLength(3);
    const raw = { tool_name: 'list_containers', args: {}, result: { containers: [{ vmid: '104', name: 'x', status: 'running' }] } };
    expect(containers([raw])!.guests[0].vmid).toBe('104');
  });

  it('un container inesistente (`{vmid, status: "unknown"}`) non dà una scheda', () => {
    expect(toolCards([{ tool_name: 'get_container_status', args: { vmid: 999 }, result: { vmid: 999, status: 'unknown' } }])).toEqual([]);
  });
});

describe('schede: quali passi contano', () => {
  it('niente scheda senza un passo di un tool noto', () => {
    expect(toolCards(undefined)).toEqual([]);
    expect(toolCards([])).toEqual([]);
    expect(toolCards([{ tool_name: 'web_search', args: {}, result: { results: [] } }, { tool_name: 'calendar_create_event', result: { status: 'success' } }])).toEqual([]);
  });

  it('salta errori, approvazioni in attesa, rifiuti e chiamate bloccate come duplicate', () => {
    const ok = listEvents([compact(1)]);
    const broken: Array<Partial<typeof ok>> = [
      { error: 'Tool non consentito' },
      { approval_required: true },
      { duplicate_blocked: true },
      { auto_denied: { reason: 'x' } },
      { result: { error: 'Errore interno calendar: boom' } },
      { result: { status: 'error', error: 'x', events: [compact(1)] } },
      { result: { denied: true } },
      { result: { events: [compact(1)], approval_required: true } },
      { result: { warning: 'Chiamata duplicata bloccata.' } },
    ];
    for (const patch of broken) expect(toolCards([{ ...ok, ...patch }]), JSON.stringify(patch)).toEqual([]);
    expect(toolCards([ok])).toHaveLength(1);
  });

  it('per ogni tool e argomenti uguali vale l\'ultimo risultato riuscito', () => {
    const first = listEvents([compact(1)]);
    const second = listEvents([compact(2), compact(3)]);
    const failedLater = { ...first, result: { error: 'x' } };
    const cards = toolCards([first, second, failedLater]);
    expect(cards).toHaveLength(1);
    expect(cards[0].data.kind === 'calendar' && cards[0].data.events.map((e) => e.uid)).toEqual(['uid-2', 'uid-3']);
  });

  it('argomenti diversi sono schede diverse, nell\'ordine dell\'ultimo passo; l\'ordine delle chiavi non conta', () => {
    const a = { ...listEvents([compact(1)]), args: { start_date: '2026-12-01', end_date: '2026-12-02' } };
    const b = { ...listEvents([compact(2)]), args: { end_date: '2026-12-09', start_date: '2026-12-08' } };
    const aAgain = { ...listEvents([compact(3)]), args: { end_date: '2026-12-02', start_date: '2026-12-01' } };
    const cards = toolCards([a, b, aAgain]);
    expect(cards.map((c) => (c.data.kind === 'calendar' ? c.data.events[0].uid : ''))).toEqual(['uid-2', 'uid-3']);
  });

  it('il prefisso del server MCP non conta', () => {
    expect(baseToolName('proxmox-mcp__list_containers')).toBe('list_containers');
    expect(baseToolName('calendar_list_events')).toBe('calendar_list_events');
  });
});

describe('schede: risultati malformati', () => {
  const bad = [
    null,
    'testo',
    42,
    [],
    {},
    { events: 'no' },
    { events: [] },
    { events: [null, 3, 'x', {}, { uid: 'a' }, { uid: 'b', summary: 'x', start: 'domani' }, { summary: 'senza uid', start: '2026-12-20T10:00:00' }] },
    { event: null },
    { event: { uid: 'a', dtstart: 12 } },
    { content: 'non è JSON' },
    { content: '{"vmid": ' },
    { content: '[1, null, "x", {"vmid": "abc", "status": "running"}, {"name": "x"}]' },
  ];

  it.each(['calendar_list_events', 'calendar_get_event', 'list_containers', 'get_container_status'])('%s: nessuna scheda e nessuna eccezione', (tool) => {
    for (const result of bad) expect(toolCards([{ tool_name: tool, args: {}, result }]), JSON.stringify(result)).toEqual([]);
  });

  it('passi storti nella trace non rompono nulla', () => {
    const trace = [null, undefined, {}, { tool_name: 5 }, { tool_name: 'calendar_list_events', args: 'x' }] as never;
    expect(toolCards(trace)).toEqual([]);
  });

  it('gli eventi validi si tengono, quelli storti no', () => {
    const data = calendar([listEvents([compact(1), null as never, { uid: 'x', start: 'boh' }, compact(2)])])!;
    expect(data.events.map((e) => e.uid)).toEqual(['uid-1', 'uid-2']);
  });
});
