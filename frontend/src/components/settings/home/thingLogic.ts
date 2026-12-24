// Le regole della scheda «Casa e servizi», senza interfaccia: cosa mostrare, cosa mandare.
import type { Thing, ThingChange, ThingLevel, ThingsView } from '../../../api/connectors';

export type ThingFilter = 'all' | 'on' | 'check';

export const NO_AREA = 'Senza area';

/** Cambiata, sparita, rinominata, o con un livello che vale diverso da quello scelto. */
export function needsCheck(thing: Thing): boolean {
  if (thing.status === 'changed' || thing.status === 'missing' || thing.renamed_from) return true;
  return Boolean(thing.setting && thing.effective_level && thing.effective_level !== thing.setting.level);
}

/** Il testo dove si cerca: nome, area, tipo. */
const haystack = (thing: Thing) => `${thing.name} ${thing.area ?? NO_AREA} ${thing.kind_label ?? ''} ${thing.id}`.toLocaleLowerCase('it');

export function filterThings(things: Thing[], query: string, filter: ThingFilter): Thing[] {
  const words = query.toLocaleLowerCase('it').split(/\s+/).filter(Boolean);
  return things.filter((thing) => {
    if (filter === 'on' && !thing.setting) return false;
    if (filter === 'check' && !needsCheck(thing)) return false;
    if (!words.length) return true;
    const text = haystack(thing);
    return words.every((word) => text.includes(word));
  });
}

export interface AreaGroup {
  /** `null`: le cose senza area. */
  area: string | null;
  name: string;
  things: Thing[];
}

/** Per area in ordine alfabetico, «Senza area» in fondo; dentro un'area resta l'ordine del server. */
export function groupByArea(things: Thing[]): AreaGroup[] {
  const groups = new Map<string | null, Thing[]>();
  for (const thing of things) {
    const area = thing.area || null;
    const group = groups.get(area);
    if (group) group.push(thing);
    else groups.set(area, [thing]);
  }
  return [...groups]
    .map(([area, list]) => ({ area, name: area ?? NO_AREA, things: list }))
    .sort((a, b) => Number(a.area === null) - Number(b.area === null) || a.name.localeCompare(b.name, 'it'));
}

/** Le cose che «Accendi le consigliate» accende: spente e consigliate «Libera», e basta. Una rinominata ha regole di prima
 * che potrebbero essere più strette: si decide una per una. */
export function bulkCandidates(things: Thing[]): Thing[] {
  return things.filter((t) => t.status === 'off' && !t.setting && t.proposed === 'free' && !t.renamed_from);
}

/** Le azioni di `wanted` che la cosa offre ancora. */
const stillOffered = (thing: Thing, wanted: string[]) => wanted.filter((id) => thing.actions.some((a) => a.id === id));

/**
 * La modifica che porta una cosa al livello scelto. Le azioni già scelte restano; accendendo, o uscendo da «Privata», si
 * omettono: il server le mette tutte.
 */
export function levelChange(thing: Thing, level: ThingLevel | null): ThingChange {
  const setting = thing.setting;
  if (level === null || level === 'private' || !setting || setting.level === 'private') return { id: thing.id, level };
  return { id: thing.id, level, actions: stillOffered(thing, setting.actions) };
}

/** Riporta le regole di una cosa rinominata sul suo id nuovo e toglie la riga vecchia, in una modifica sola. */
export function carryOver(thing: Thing, old: Thing): ThingChange[] {
  const setting = old.setting!;
  const moved: ThingChange =
    setting.level === 'private'
      ? { id: thing.id, level: setting.level }
      : { id: thing.id, level: setting.level, actions: stillOffered(thing, setting.actions) };
  return [moved, { id: old.id, level: null }];
}

/** Come sarà la tabella se il server accetta: si mostra mentre salva, e basta toglierla se non salva. */
export function applyChanges(view: ThingsView, changes: ThingChange[]): ThingsView {
  const byId = new Map(changes.map((c) => [c.id, c]));
  const resources = view.resources.flatMap((thing): Thing[] => {
    const change = byId.get(thing.id);
    if (!change) return [thing];
    const { level } = change;
    if (level === null) {
      // Una riga che il servizio non ha esce dall'elenco con la sua regola
      if (thing.status === 'missing' || thing.status === 'unknown') return [];
      return [{ ...thing, setting: null, effective_level: null, status: 'off' }];
    }
    const actions = level === 'private' ? [] : (change.actions ?? thing.actions.map((a) => a.id));
    return [
      {
        ...thing,
        setting: { level, actions, origin: level === thing.proposed ? 'proposed' : 'user' },
        effective_level: null,
        status: 'ok',
        renamed_from: null,
      },
    ];
  });
  return { ...view, resources };
}
