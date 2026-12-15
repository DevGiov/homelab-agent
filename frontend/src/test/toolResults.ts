// Risultati di tool com'è fatta la trace di un messaggio: le forme sono quelle del backend (calendar_tool.py, test_calendar_label_tools.py)
// e di Proxmox (ProxmoxMcp: lxc.get e lxc/<vmid>/status/current; il client MCP dà un array come `{content: "<testo JSON>"}`).
import type { TraceStep } from '../utils/toolCards';

export const listEvents = (events: object[], extra: object = {}): TraceStep => ({
  tool_name: 'calendar_list_events',
  args: { start_date: '2026-12-20', end_date: '2026-12-31' },
  result: { status: 'success', range: { start: '2026-12-20T00:00:00', end: '2026-12-31T23:59:59' }, total: events.length, returned: events.length, events, ...extra },
});

/** Un evento come lo dà `compact_event`. */
export const compact = (n: number, extra: object = {}) => ({
  uid: `uid-${n}`, summary: `Evento ${n}`, start: '2026-12-20T10:00:00', end: '2026-12-20T11:00:00', all_day: false, calendar: 'Personale', ...extra,
});

export const getEvent: TraceStep = {
  tool_name: 'calendar_get_event',
  args: { event_id: 'ev-9' },
  result: {
    status: 'success',
    event: {
      id: 'ev-9', uid: 'ev-9', summary: 'Prova generale', dtstart: '2026-12-22T20:30:00', dtend: '2026-12-22T23:00:00', all_day: false,
      location: 'Teatro comunale', label_id: 'l1', label: { id: 'l1', name: 'Maschera', color: '#a855f7' }, display_color: '#a855f7',
      calendar_name: 'Personale', calendar_color: '#3b82f6', status: 'confirmed', is_utc: false, recurrence_exdates: [],
    },
  },
};

export const listLabels: TraceStep = {
  tool_name: 'calendar_list_labels',
  args: {},
  result: { status: 'success', count: 2, labels: [{ name: 'Assenze', color: 'red', events: 2 }, { name: 'Maschera', color: 'purple', events: 0 }], palette: ['red', 'purple'] },
};

const GUESTS = [
  { vmid: 122, name: 'nextcloud', status: 'running', cpus: 4, mem: 3758096384, maxmem: 4294967296, uptime: 604800 },
  { vmid: 103, name: 'pihole', status: 'running', cpus: 1, mem: 268435456, maxmem: 1073741824, uptime: 1209600 },
  { vmid: 123, name: 'nextcloud-test', status: 'stopped', cpus: 2, mem: 0, maxmem: 2147483648, uptime: 0 },
];

export const listContainers = (guests: object[] = GUESTS, tool = 'proxmox-mcp__list_containers'): TraceStep => ({
  tool_name: tool, args: {}, result: { content: JSON.stringify(guests, null, 2) },
});

export const containerStatus: TraceStep = {
  tool_name: 'proxmox-mcp__get_container_status',
  args: { vmid: 122 },
  result: { vmid: 122, name: 'nextcloud', status: 'running', cpu: 0.0712, cpus: 4, mem: 3758096384, maxmem: 4294967296, disk: 5368709120, maxdisk: 21474836480, swap: 402653184, maxswap: 536870912, uptime: 604800 },
};
