import React, { useCallback, useDeferredValue, useMemo, useState } from 'react';
import { ChevronDown, ChevronRight, Loader2, RefreshCw } from 'lucide-react';
import type { ThingChange, ThingsView } from '../../../api/connectors';
import type { Confirm } from '../../../hooks/useConfirm';
import { touchButtonClass, touchFieldClass } from '../touchStyles';
import { ThingRow } from './ThingRow';
import { bulkCandidates, filterThings, groupByArea, type AreaGroup, type ThingFilter } from './thingLogic';

const FILTERS: Array<[ThingFilter, string]> = [
  ['all', 'Tutte'],
  ['on', "Accese per l'agente"],
  ['check', 'Da controllare'],
];

interface ThingListProps {
  view: ThingsView;
  saving: Set<string>;
  loading: boolean;
  onReload: () => void;
  onApply: (changes: ThingChange[], success?: string) => void;
  confirm: Confirm;
}

export const ThingList: React.FC<ThingListProps> = ({ view, saving, loading, onReload, onApply, confirm }) => {
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState<ThingFilter>('all');
  const [folded, setFolded] = useState<ReadonlySet<string>>(new Set());
  // La casella risponde subito, l'elenco segue appena può
  const searched = useDeferredValue(query);

  const byId = useMemo(() => new Map(view.resources.map((t) => [t.id, t])), [view]);
  const groups = useMemo(() => groupByArea(filterThings(view.resources, searched, filter)), [view, searched, filter]);
  const searching = searched.trim() !== '';

  const fold = (name: string) =>
    setFolded((current) => {
      const next = new Set(current);
      if (!next.delete(name)) next.add(name);
      return next;
    });

  const turnOnRecommended = useCallback(
    async (group: AreaGroup) => {
      const things = bulkCandidates(group.things);
      const confirmed = await confirm({
        title: `Accendere come «Libera» in «${group.name}»?`,
        message: `L'agente userà queste cose senza chiedere:\n${things.map((t) => `• ${t.name}`).join('\n')}`,
        confirmLabel: 'Accendi',
      });
      if (confirmed) onApply(things.map((t) => ({ id: t.id, level: 'free' })), 'Cose accese.');
    },
    [confirm, onApply],
  );

  return (
    <div className="stack-y-3">
      {!view.reachable && (
        <div role="alert" className="rounded-lg border border-amber-500/40 bg-amber-500/10 p-2.5 text-xs text-amber-200 [overflow-wrap:anywhere]">
          {view.error ?? 'Il servizio non risponde.'} Qui sotto ci sono solo le cose che avevi acceso: per ora puoi soltanto spegnerle.
        </div>
      )}

      <div className="stack-y-2">
        <div className="flex gap-2">
          <input
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Cerca"
            aria-label="Cerca tra le cose"
            className={`${touchFieldClass} flex-1 min-w-0`}
          />
          <button type="button" onClick={onReload} disabled={loading} aria-label="Ricarica le cose" title="Ricarica le cose" className={`${touchButtonClass} min-w-10 shrink-0`}>
            <RefreshCw size={14} className={loading ? 'animate-spin' : ''} aria-hidden="true" />
          </button>
        </div>
        <div role="group" aria-label="Quali cose mostrare" className="flex flex-wrap gap-1">
          {FILTERS.map(([id, label]) => (
            <button
              key={id}
              type="button"
              aria-pressed={filter === id}
              onClick={() => setFilter(id)}
              className={`min-h-10 px-3 rounded-lg border text-xs cursor-pointer ${
                filter === id ? 'border-accent bg-accent text-accent-contrast font-semibold' : 'border-border text-fg-muted hover:text-fg'
              }`}
            >
              {label}
            </button>
          ))}
        </div>
      </div>

      {groups.length === 0 && (
        <p className="text-xs text-fg-muted">{view.resources.length === 0 ? 'Nessuna cosa da mostrare.' : 'Nessuna cosa corrisponde.'}</p>
      )}

      {groups.map((group) => {
        // Cercando si vede tutto ciò che corrisponde, anche nelle stanze chiuse
        const open = searching || !folded.has(group.name);
        const recommended = bulkCandidates(group.things);
        return (
          <section key={group.name} aria-label={group.name} className="rounded-xl border border-border bg-panel/60 px-3">
            <div className="flex flex-wrap items-center justify-between gap-2 py-1">
              <h4 className="min-w-0">
                <button
                  type="button"
                  aria-expanded={open}
                  onClick={() => fold(group.name)}
                  className="inline-flex items-center gap-1.5 min-h-10 text-xs font-semibold text-fg cursor-pointer text-left [overflow-wrap:anywhere]"
                >
                  {open ? <ChevronDown size={14} aria-hidden="true" /> : <ChevronRight size={14} aria-hidden="true" />}
                  {group.name}
                  <span className="text-fg-muted font-normal">({group.things.length})</span>
                </button>
              </h4>
              {recommended.length > 0 && view.reachable && (
                <button type="button" onClick={() => turnOnRecommended(group)} className={touchButtonClass}>
                  Accendi le consigliate ({recommended.length})
                </button>
              )}
            </div>
            {open && (
              <ul className="border-t border-border/60 stack-divide-y stack-divide-border/40">
                {group.things.map((thing) => (
                  <ThingRow
                    key={thing.id}
                    thing={thing}
                    previous={thing.renamed_from ? byId.get(thing.renamed_from) : undefined}
                    saving={saving.has(thing.id)}
                    onApply={onApply}
                  />
                ))}
              </ul>
            )}
          </section>
        );
      })}

      {loading && (
        <p className="flex items-center gap-2 text-xs text-fg-muted">
          <Loader2 size={13} className="animate-spin" aria-hidden="true" /> Aggiorno...
        </p>
      )}
    </div>
  );
};
