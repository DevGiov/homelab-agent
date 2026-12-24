import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { getThings, putThings, type Thing, type ThingChange, type ThingsView } from '../../../api/connectors';
import { ApiError } from '../../../api/http';
import type { Confirm } from '../../../hooks/useConfirm';
import type { Notify } from '../../../hooks/useFeedback';
import { formatApiError } from '../../../utils/error';
import { levelLabel } from './levels';
import { applyChanges } from './thingLogic';

// Una coda per connettore, fuori dal componente: richiudendo e riaprendo la scheda una lettura non sorpassa un salvataggio
// ancora in viaggio, e due salvataggi non si incrociano mai
const queues = new Map<string, Promise<unknown>>();

function enqueue(key: string, job: () => Promise<void>): Promise<void> {
  const next = (queues.get(key) ?? Promise.resolve()).then(job);
  queues.set(key, next.catch(() => undefined));
  return next;
}

interface Detail {
  code?: string;
  ids?: string[];
  errors?: Record<string, string>;
}

const detailOf = (err: unknown): Detail =>
  err instanceof ApiError && err.detail && typeof err.detail === 'object' ? (err.detail as Detail) : {};

/** Cosa diventa possibile con un livello meno stretto di quello consigliato. */
function consequence(thing: Thing, change: ThingChange): string {
  const actions = thing.actions.filter((a) => !change.actions || change.actions.includes(a.id)).map((a) => a.label);
  const what = actions.length ? ` Azioni che potrà fare: ${actions.join(', ')}.` : '';
  if (change.level === 'private') return "l'agente non potrà più agire, e leggerà lo stato come dato privato.";
  const effect =
    change.level === 'free'
      ? "l'agente potrà usarla senza chiedere conferma, e il suo stato potrà arrivare anche a un modello che non è in casa."
      : 'basterà un sì valido per tutta la chat o per sempre (o la sicurezza «Auto» o «Dangerous») perché agisca senza chiedere, e il suo stato potrà arrivare anche a un modello che non è in casa.';
  return `${effect}${what}`;
}

function confirmText(things: Thing[], changes: ThingChange[], ids: string[]): string {
  return ids
    .map((id) => {
      const thing = things.find((t) => t.id === id);
      const change = changes.find((c) => c.id === id);
      if (!thing || !change?.level) return id;
      const where = thing.area ? ` (${thing.area})` : '';
      const kind = thing.kind_label ? `, ${thing.kind_label},` : '';
      return `«${thing.name}»${where}${kind} è consigliata «${levelLabel(thing.proposed)}». Con «${levelLabel(change.level)}» ${consequence(thing, change)}`;
    })
    .join('\n\n');
}

function failureText(err: unknown, things: Thing[]): string {
  const errors = detailOf(err).errors;
  if (errors) {
    return Object.entries(errors)
      .map(([id, problem]) => `${things.find((t) => t.id === id)?.name ?? id}: ${problem}`)
      .join(' ');
  }
  return formatApiError(err);
}

/**
 * Le cose di un connettore. Ogni modifica si vede subito (`view` è la risposta del server con sopra le modifiche in
 * viaggio) e, se non si salva, sparisce. I salvataggi vanno in fila, uno per volta.
 */
export function useThings(connectorId: string, notify: Notify, confirm: Confirm) {
  const [server, setServer] = useState<ThingsView | null>(null);
  const [pending, setPending] = useState<Array<{ seq: number; changes: ThingChange[] }>>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const sequence = useRef(0);
  // L'ultima risposta del server, per chi lavora in coda (i nomi nei messaggi)
  const latest = useRef<Thing[]>([]);

  const accept = useCallback((view: ThingsView) => {
    latest.current = view.resources;
    setServer(view);
    setLoadError(null);
  }, []);

  const load = useCallback(() => {
    setLoading(true);
    return enqueue(connectorId, async () => {
      try {
        accept(await getThings(connectorId));
      } catch (err) {
        setLoadError(formatApiError(err));
      } finally {
        setLoading(false);
      }
    });
  }, [accept, connectorId]);

  useEffect(() => {
    load();
  }, [load]);

  const apply = useCallback(
    (changes: ThingChange[], success?: string) => {
      const seq = ++sequence.current;
      setPending((list) => [...list, { seq, changes }]);
      return enqueue(connectorId, async () => {
        try {
          let next: ThingsView;
          try {
            next = await putThings(connectorId, changes);
          } catch (err) {
            const detail = detailOf(err);
            if (detail.code !== 'confirm_required') throw err;
            const confirmed = await confirm({
              message: confirmText(latest.current, changes, detail.ids ?? changes.map((c) => c.id)),
              confirmLabel: 'Conferma',
            });
            if (!confirmed) return;
            next = await putThings(connectorId, changes, true);
          }
          accept(next);
          if (success) notify('success', success);
        } catch (err) {
          notify('error', `Non salvato. ${failureText(err, latest.current)}`);
          // Il server può avere una situazione diversa (servizio spento, cosa sparita): si rilegge
          try {
            accept(await getThings(connectorId));
          } catch {
            // resta ciò che c'era
          }
        } finally {
          setPending((list) => list.filter((p) => p.seq !== seq));
        }
      });
    },
    [accept, confirm, connectorId, notify],
  );

  const view = useMemo(() => server && pending.reduce((v, p) => applyChanges(v, p.changes), server), [server, pending]);
  const saving = useMemo(() => new Set(pending.flatMap((p) => p.changes.map((c) => c.id))), [pending]);

  return { view, saving, loading, loadError, load, apply };
}
