import React from 'react';
import { GitBranch, Loader2, Play, RefreshCw } from 'lucide-react';
import type { BranchesState } from '../../hooks/useBranches';
import { branchDistance } from '../../utils/branchLabels';
import { formatDate } from '../../utils/projectLabels';
import { secondaryButtonClass } from '../settings/channels/channelStyles';

interface Props {
  branches: BranchesState;
  onContinue: (branch: string) => void;
}

/** I rami di lavoro (`wip/` e `agent/`) del repository collegato: da ognuno si continua. */
export const ProjectBranches: React.FC<Props> = ({ branches, onContinue }) => {
  const { data, error, loading, reload } = branches;
  return (
    <section aria-label="Rami del repository" className="stack-y-2">
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-xs font-semibold text-fg-muted uppercase tracking-wide">Rami</h3>
        <button
          type="button"
          onClick={reload}
          disabled={loading}
          aria-label="Aggiorna i rami"
          title="Aggiorna i rami"
          className="p-1.5 rounded-lg border border-border text-fg-muted hover:text-fg hover:bg-panel-hover cursor-pointer disabled:opacity-50"
        >
          <RefreshCw size={13} className={loading ? 'animate-spin' : ''} aria-hidden="true" />
        </button>
      </div>
      {loading && (
        <p role="status" className="flex items-center gap-1.5 text-xs text-fg-muted">
          <Loader2 size={12} className="animate-spin" aria-hidden="true" /> Carico i rami...
        </p>
      )}
      {error && (
        <p role="alert" className="text-xs text-rose-300 [overflow-wrap:anywhere]">
          Elenco dei rami non disponibile. {error}
        </p>
      )}
      {data && !data.fetched && <p className="text-xs text-amber-300">Il remoto non risponde: l'elenco dei rami può essere vecchio.</p>}
      {data && data.branches.length === 0 && <p className="text-xs text-fg-muted">Nessun ramo di lavoro sul remoto.</p>}
      {data && data.branches.length > 0 && (
        <ul className="stack-y-2">
          {data.branches.map((b) => (
            <li key={b.name} className="rounded-xl border border-border bg-panel/60 p-3 flex flex-col sm:flex-row sm:items-center gap-2 min-w-0">
              <div className="flex-1 min-w-0 stack-y-1">
                <p className="flex items-start gap-1.5 text-xs font-mono text-fg">
                  <GitBranch size={12} className="shrink-0 mt-0.5" aria-hidden="true" />
                  <span className="min-w-0 [overflow-wrap:anywhere]">{b.name}</span>
                </p>
                <p className="text-xs text-fg-muted [overflow-wrap:anywhere]">{b.subject}</p>
                <p className="text-xs text-fg-muted [overflow-wrap:anywhere]">
                  {formatDate(b.date)} · rispetto a {data.default}: {branchDistance(b)}
                </p>
              </div>
              <button type="button" onClick={() => onContinue(b.name)} aria-label={`Continua da ${b.name}`} className={`${secondaryButtonClass} w-fit`}>
                <Play size={12} aria-hidden="true" /> Continua
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
};
