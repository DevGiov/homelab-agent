// Schede dai risultati dei tool del turno (W25, passo 3): si leggono solo dalla trace del messaggio, cioè ciò che il modello ha
// visto. Qui sta la parte pura: quali passi contano e come si legge il risultato di ciascun tool. Il disegno è in
// components/chat/ToolCards.tsx. Per aggiungere un tool: una funzione in CARD_PARSERS (e, se è un genere nuovo di scheda, il
// suo disegno).
import { LABEL_PALETTE } from './calendarLabels';

export interface TraceStep {
  tool_name: string;
  args?: Record<string, unknown>;
  result?: unknown;
  output?: unknown;
  error?: string | null;
  approval_required?: boolean;
  duplicate_blocked?: boolean;
  auto_denied?: unknown;
}

export interface CardEvent {
  uid: string;
  title: string;
  /** Il giorno, `AAAA-MM-GG`. */
  day: string;
  /** Orari `HH:MM`; assenti per un evento di tutto il giorno. */
  start?: string;
  end?: string;
  allDay: boolean;
  location?: string;
  labelName?: string;
  /** Colore `#rrggbb` dell'etichetta, se il risultato lo porta (calendar_get_event). */
  labelColor?: string;
  cancelled: boolean;
}

export interface CalendarCardData {
  kind: 'calendar';
  events: CardEvent[];
  /** Quanti eventi ci sono in tutto nell'intervallo, se il risultato lo dice (calendar_list_events). */
  total?: number;
}

export interface Guest {
  vmid: string;
  name: string;
  /** `running`, `stopped` o altro (il testo di Proxmox). */
  status: string;
  /** Percentuale di CPU in uso (0-100). */
  cpuPct?: number;
  mem?: number;
  maxmem?: number;
  disk?: number;
  maxdisk?: number;
}

export interface ContainersCardData {
  kind: 'containers';
  guests: Guest[];
}

export type ToolCardData = CalendarCardData | ContainersCardData;
export interface ToolCard {
  key: string;
  tool: string;
  data: ToolCardData;
}

const isRecord = (v: unknown): v is Record<string, unknown> => typeof v === 'object' && v !== null && !Array.isArray(v);
const str = (v: unknown): string | undefined => (typeof v === 'string' && v.trim() ? v.trim() : undefined);
const num = (v: unknown): number | undefined => (typeof v === 'number' && Number.isFinite(v) ? v : undefined);

/** Il nome del tool senza il prefisso del server MCP (`proxmox-mcp__list_containers` → `list_containers`). */
export const baseToolName = (name: string): string => name.split('__').pop() || name;

/** Un risultato che si può mostrare: niente errori, rifiuti, approvazioni in attesa o chiamate bloccate come duplicate. */
function isSuccessful(step: TraceStep): boolean {
  if (step.error || step.approval_required || step.duplicate_blocked || step.auto_denied) return false;
  const result = step.result ?? step.output;
  if (!isRecord(result)) return false;
  if (result.error || result.denied || result.approval_required || result.duplicate_blocked || result.warning) return false;
  return !['error', 'not_found', 'denied'].includes(String(result.status ?? ''));
}

function stableJson(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(stableJson).join(',')}]`;
  if (isRecord(value)) {
    return `{${Object.keys(value)
      .sort()
      .map((k) => `${JSON.stringify(k)}:${stableJson(value[k])}`)
      .join(',')}}`;
  }
  return JSON.stringify(value) ?? 'null';
}

// --- Calendario --------------------------------------------------------------------------------------------

const DATE_TIME = /^(\d{4}-\d{2}-\d{2})(?:[T ](\d{2}):(\d{2}))?/;

function toCardEvent(raw: unknown, fields: { start: string; end: string }): CardEvent | null {
  if (!isRecord(raw)) return null;
  const uid = str(raw.uid);
  const start = DATE_TIME.exec(str(raw[fields.start]) ?? '');
  if (!uid || !start) return null;
  const allDay = raw.all_day === true;
  const end = DATE_TIME.exec(str(raw[fields.end]) ?? '');
  const label = raw.label;
  const labelRecord = isRecord(label) ? label : undefined;
  const labelColor = str(labelRecord?.color);
  return {
    uid,
    title: str(raw.summary) ?? '(senza titolo)',
    day: start[1],
    start: !allDay && start[2] ? `${start[2]}:${start[3]}` : undefined,
    end: !allDay && end && end[1] === start[1] && end[2] ? `${end[2]}:${end[3]}` : undefined,
    allDay,
    location: str(raw.location),
    labelName: str(labelRecord?.name) ?? str(label),
    labelColor: labelColor && /^#[0-9a-f]{6}$/i.test(labelColor) ? labelColor : undefined,
    cancelled: raw.status === 'cancelled',
  };
}

function sortedEvents(events: CardEvent[]): CardEvent[] {
  return [...events].sort((a, b) => a.day.localeCompare(b.day) || (a.start ?? '').localeCompare(b.start ?? ''));
}

/** calendar_list_events: `{status, total, returned, events: [{uid, summary, start, end, all_day, location?, label?}], truncated?}`. */
function parseCalendarList(result: Record<string, unknown>): CalendarCardData | null {
  if (!Array.isArray(result.events)) return null;
  const events = result.events.map((e) => toCardEvent(e, { start: 'start', end: 'end' })).filter((e): e is CardEvent => e !== null);
  if (events.length === 0) return null;
  return { kind: 'calendar', events: sortedEvents(events), total: num(result.total) };
}

/** calendar_get_event: `{status, event: {uid, summary, dtstart, dtend, all_day, location, label: {id, name, color}, ...}}`. */
function parseCalendarEvent(result: Record<string, unknown>): CalendarCardData | null {
  const event = toCardEvent(result.event, { start: 'dtstart', end: 'dtend' });
  return event ? { kind: 'calendar', events: [event] } : null;
}

/** I colori `{nome minuscolo: #rrggbb}` di un risultato di calendar_list_labels (`labels: [{name, color: chiave}]`). */
export function labelColorsFromTrace(trace: ReadonlyArray<TraceStep> | undefined): Record<string, string> {
  const colors: Record<string, string> = {};
  for (const step of trace ?? []) {
    if (baseToolName(step.tool_name) !== 'calendar_list_labels' || !isSuccessful(step)) continue;
    const labels = (step.result ?? step.output) as Record<string, unknown>;
    if (!Array.isArray(labels.labels)) continue;
    for (const label of labels.labels) {
      if (!isRecord(label)) continue;
      const name = str(label.name);
      const color = str(label.color);
      const hex = LABEL_PALETTE.find((p) => p.key === color)?.color ?? (color && /^#[0-9a-f]{6}$/i.test(color) ? color : undefined);
      if (name && hex) colors[name.toLowerCase()] = hex;
    }
  }
  return colors;
}

// --- Container ---------------------------------------------------------------------------------------------

/** MCP: un oggetto JSON arriva com'è, un array come `{content: "<testo JSON>"}` (app/mcp/client.py). */
function jsonPayload(result: Record<string, unknown>): unknown {
  if (typeof result.content === 'string') {
    try {
      return JSON.parse(result.content);
    } catch {
      return undefined;
    }
  }
  return result;
}

function toGuest(raw: unknown): Guest | null {
  if (!isRecord(raw)) return null;
  const id = raw.vmid;
  const vmid = typeof id === 'number' && Number.isFinite(id) ? String(id) : typeof id === 'string' && /^\d+$/.test(id) ? id : undefined;
  const status = str(raw.status);
  if (!vmid || !status) return null;
  const cpu = num(raw.cpu);
  return {
    vmid,
    name: str(raw.name) ?? `CT ${vmid}`,
    status: status.toLowerCase(),
    cpuPct: cpu !== undefined && status === 'running' ? Math.round(cpu * 1000) / 10 : undefined,
    mem: num(raw.mem),
    maxmem: num(raw.maxmem),
    disk: num(raw.disk),
    maxdisk: num(raw.maxdisk),
  };
}

/** list_containers: array `[{vmid, name, status, cpus, mem, maxmem, uptime, ...}]`; get_container_status: lo stesso oggetto (con `cpu`, `disk`, `maxdisk`). */
function parseContainers(result: Record<string, unknown>): ContainersCardData | null {
  const payload = jsonPayload(result);
  const list = Array.isArray(payload) ? payload : isRecord(payload) && Array.isArray(payload.containers) ? payload.containers : isRecord(payload) ? [payload] : [];
  const guests = list.map(toGuest).filter((g): g is Guest => g !== null);
  // Un container inesistente risponde `{vmid, status: "unknown"}` e nient'altro: non c'è nulla da mostrare
  const known = guests.filter((g) => !(g.status === 'unknown' && g.mem === undefined && g.maxmem === undefined));
  if (known.length === 0) return null;
  return { kind: 'containers', guests: [...known].sort((a, b) => Number(a.vmid) - Number(b.vmid)) };
}

/** Il registro: nome del tool (senza prefisso) → come si legge il suo risultato. null se non c'è nulla da mostrare. */
export const CARD_PARSERS: Record<string, (result: Record<string, unknown>) => ToolCardData | null> = {
  calendar_list_events: parseCalendarList,
  calendar_get_event: parseCalendarEvent,
  list_containers: parseContainers,
  get_container_status: parseContainers,
};

/**
 * Le schede di un messaggio. Contano solo i passi riusciti dei tool del registro; per ogni tool e argomenti uguali vale
 * l'ultimo. Un risultato che non si legge non dà una scheda (mai un errore).
 */
export function toolCards(trace: ReadonlyArray<TraceStep> | undefined): ToolCard[] {
  const last = new Map<string, { index: number; step: TraceStep }>();
  (trace ?? []).forEach((step, index) => {
    if (!step || typeof step.tool_name !== 'string' || !CARD_PARSERS[baseToolName(step.tool_name)] || !isSuccessful(step)) return;
    const key = `${baseToolName(step.tool_name)}|${stableJson(step.args ?? {})}`;
    last.delete(key); // vale l'ultimo, e prende il suo posto nell'ordine
    last.set(key, { index, step });
  });
  const cards: ToolCard[] = [];
  for (const [key, { step }] of last) {
    const tool = baseToolName(step.tool_name);
    try {
      const data = CARD_PARSERS[tool]((step.result ?? step.output) as Record<string, unknown>);
      if (data) cards.push({ key, tool, data });
    } catch {
      // Un risultato storto non dà una scheda
    }
  }
  return cards;
}
