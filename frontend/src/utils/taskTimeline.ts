// La cronologia di un task (W17): dal registro degli eventi alle righe della pagina. Funzioni pure.
import { isActiveTask, type TaskApproval, type TaskEvent, type TaskStatus } from '../api/tasks';

export type StepState = 'running' | 'waiting' | 'done' | 'failed' | 'interrupted';

export interface StepItem {
  kind: 'step';
  key: string;
  index: number | null;
  tool: string;
  summary: string;
  /** `running`: in corso; `waiting`: aspetta una tua approvazione; `interrupted`: il task è finito prima che il passo si chiudesse. */
  state: StepState;
  /** Gli argomenti e il risultato accorciati dal backend; mancano nei task più vecchi, o quando contenevano un segreto. */
  argsPreview?: string;
  resultPreview?: string;
  durationMs?: number;
  /** Quante immagini ha restituito il tool. */
  images?: number;
  /** Ciò che il modello ha scritto prima della chiamata (ISS-64). */
  note?: string;
  ts: string;
}

export interface ApprovalItem {
  kind: 'approval';
  key: string;
  requestId: string;
  messageId: string | null;
  decision: TaskApproval['decision'];
  ts: string;
}

export interface EffectItem {
  kind: 'effect';
  key: string;
  eventId: number | null;
  summary: string;
  reversible: boolean;
  undone: boolean;
  note?: string;
  ts: string;
}

export interface NoteItem {
  kind: 'note';
  key: string;
  text: string;
  source?: string;
  ts: string;
}

export interface StatusItem {
  kind: 'status';
  key: string;
  status: TaskStatus;
  reason?: string;
  ts: string;
}

export interface RevertItem {
  kind: 'revert';
  key: string;
  tool: string;
  ok: boolean;
  error?: string;
  ts: string;
}

export type TimelineItem = StepItem | ApprovalItem | EffectItem | NoteItem | StatusItem | RevertItem;

const str = (v: unknown): string | undefined => (typeof v === 'string' && v ? v : undefined);

/**
 * Le righe della pagina, nell'ordine in cui il task le ha scritte. Un passo è un `start` con il suo `end` (stesso indice e
 * stesso tool: i passi in parallelo hanno lo stesso indice); una fine senza inizio, come quella di un passo ripreso dopo
 * un'approvazione, è un passo a sé. Un passo aperto a task finito è `interrupted`: non resta "in corso". Una richiesta di
 * approvazione e la sua decisione sono una riga sola. Gli eventi del lavoro esterno (`job`, `job_result`) e quelli di
 * contabilità non sono righe.
 */
export function buildTimeline(events: TaskEvent[], status: TaskStatus): TimelineItem[] {
  const items: TimelineItem[] = [];
  const open = new Map<string, StepItem[]>();
  const approvals = new Map<string, ApprovalItem>();
  const undone = new Set(events.filter((e) => e.type === 'revert' && e.data?.ok).map((e) => e.data?.effect));
  const active = isActiveTask(status);

  events.forEach((e, i) => {
    const key = `${e.id ?? `i${i}`}`;
    const d = e.data ?? {};
    if (e.type === 'step') {
      const index = typeof d.index === 'number' ? d.index : null;
      const slot = `${index}|${d.tool ?? ''}`;
      const fields = {
        argsPreview: str(d.args_preview),
        resultPreview: str(d.result_preview),
        durationMs: typeof d.duration_ms === 'number' ? d.duration_ms : undefined,
        note: str(d.note),
        images: typeof d.images === 'number' && d.images > 0 ? d.images : undefined,
      };
      if (d.phase === 'start') {
        const item: StepItem = { kind: 'step', key, index, tool: String(d.tool ?? ''), summary: str(d.summary) ?? String(d.tool ?? ''), state: 'running', ts: e.ts, ...fields };
        open.set(slot, [...(open.get(slot) ?? []), item]);
        items.push(item);
        return;
      }
      const waiting = open.get(slot);
      const match = waiting?.shift();
      const state: StepState = d.ok ? 'done' : 'failed';
      if (match) {
        match.state = state;
        // La fine ha anche il risultato e la durata; l'inizio ha gli argomenti e la nota: ciò che manca all'uno lo dà l'altro
        match.argsPreview ??= fields.argsPreview;
        match.resultPreview ??= fields.resultPreview;
        match.durationMs ??= fields.durationMs;
        match.note ??= fields.note;
        match.images ??= fields.images;
        if (str(d.summary)) match.summary = str(d.summary)!;
        return;
      }
      items.push({ kind: 'step', key, index, tool: String(d.tool ?? ''), summary: str(d.summary) ?? String(d.tool ?? ''), state, ts: e.ts, ...fields });
    } else if (e.type === 'approval') {
      const requestId = String(d.request_id ?? '');
      const known = approvals.get(requestId);
      if (known) {
        if (d.decision) known.decision = d.decision;
        return;
      }
      const item: ApprovalItem = { kind: 'approval', key, requestId, messageId: str(d.message_id) ?? null, decision: d.decision ?? null, ts: e.ts };
      approvals.set(requestId, item);
      items.push(item);
    } else if (e.type === 'effect') {
      items.push({ kind: 'effect', key, eventId: e.id ?? null, summary: str(d.summary) ?? String(d.tool ?? ''), reversible: !!d.reversible, undone: e.id != null && undone.has(e.id), note: str(d.note), ts: e.ts });
    } else if (e.type === 'note') {
      items.push({ kind: 'note', key, text: String(d.text ?? ''), source: str(d.source), ts: e.ts });
    } else if (e.type === 'status') {
      items.push({ kind: 'status', key, status: d.status, reason: str(d.reason), ts: e.ts });
    } else if (e.type === 'revert') {
      items.push({ kind: 'revert', key, tool: String(d.tool ?? ''), ok: !!d.ok, error: str(d.error), ts: e.ts });
    }
  });

  // Un passo ancora aperto: aspetta un'approvazione che non è stata decisa, lavora (task attivo) o è rimasto a metà
  const pending = [...approvals.values()].some((a) => !a.decision);
  const stillOpen = [...open.values()].flat();
  stillOpen.forEach((step, n) => {
    if (!active) step.state = 'interrupted';
    else if (pending && n === stillOpen.length - 1) step.state = 'waiting';
  });
  return items;
}

/** Quanti passi: `done` e `failed` sono passi fatti; quelli in corso o interrotti non contano. */
export const stepCount = (items: TimelineItem[]): number => items.filter((i) => i.kind === 'step' && (i.state === 'done' || i.state === 'failed')).length;

/** La richiesta e ciò che ci si è aggiunto: le note dell'utente, in ordine. */
export const taskNotes = (items: TimelineItem[]): NoteItem[] => items.filter((i): i is NoteItem => i.kind === 'note');
