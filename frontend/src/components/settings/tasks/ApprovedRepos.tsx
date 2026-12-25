import React, { useEffect, useState } from 'react';
import { externalErrorMessage, getExecutorRepos, type ExecutorRepo } from '../../../api/executors';
import type { ExecutorSettings } from '../../../api/settings';
import { inputClass } from '../providers/providerStyles';
import { FieldHead } from '../channels/channelParts';
import type { ApplySection } from './TaskTab';

/** Oltre questo numero compare la ricerca. */
const SEARCH_FROM = 8;

interface Props {
  settings: ExecutorSettings;
  apply: ApplySection;
  disabled: boolean;
}

/** I repository approvati: una casella per ogni repository del runner. */
export const ApprovedRepos: React.FC<Props> = ({ settings, apply, disabled }) => {
  const [repos, setRepos] = useState<ExecutorRepo[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState('');
  const approved = settings.approved_repos.value;
  // Con un altro runner, o un altro token, l'elenco si rilegge
  const runnerKey = `${settings.enabled.value}|${settings.runner_url.value}|${settings.secrets.runner_token.set}`;

  useEffect(() => {
    let alive = true;
    getExecutorRepos()
      .then((r) => alive && (setRepos(r.repos), setLoadError(null)))
      .catch((err) => alive && (setRepos([]), setLoadError(externalErrorMessage(err))));
    return () => {
      alive = false;
    };
  }, [runnerKey]);

  const known = new Set((repos ?? []).map((r) => r.path));
  // Quelli approvati che il runner non offre più: si vedono, e al prossimo cambio escono (il backend li rifiuterebbe)
  const gone = repos && !loadError ? approved.filter((p) => !known.has(p)) : [];
  const q = filter.trim().toLowerCase();
  const rows = [...gone, ...(repos ?? []).map((r) => r.path)].filter((p) => p.toLowerCase().includes(q));

  const save = (next: string[] | null) => {
    if (disabled) return;
    setError(null);
    void apply('executors', { fields: { approved_repos: next } }, undefined, setError);
  };
  const toggle = (path: string, on: boolean) => {
    const kept = approved.filter((p) => p !== path && known.has(p));
    save(on ? [...kept, path] : kept);
  };

  return (
    <fieldset className="stack-y-1.5 min-w-0" aria-label="Repository approvati">
      <FieldHead label="Repository approvati" testKey="approved_repos" source={settings.approved_repos.source} onReset={() => save(null)} disabled={disabled} />
      <p className="text-xs text-fg-muted leading-relaxed">
        In un repository approvato, alla fine di un lavoro il ramo si pubblica sul remoto da solo; il ramo principale mai.
      </p>
      {repos === null && <p className="text-xs text-fg-muted">Carico i repository...</p>}
      {loadError && (
        <>
          <p role="alert" className="text-xs text-rose-300 [overflow-wrap:anywhere]">
            {loadError}
          </p>
          {approved.length > 0 && <p className="text-xs text-fg-muted [overflow-wrap:anywhere]">Approvati ora: {approved.join(', ')}.</p>}
        </>
      )}
      {(repos?.length ?? 0) > SEARCH_FROM && (
        <input
          type="text"
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
          placeholder="Cerca un repository"
          aria-label="Cerca fra i repository da approvare"
          className={`${inputClass} font-mono`}
        />
      )}
      {rows.length > 0 && (
        <ul className="max-h-48 overflow-y-auto rounded-lg border border-border p-1">
          {rows.map((path) => (
            <li key={path}>
              <label className="flex items-start gap-2 px-1.5 py-1.5 rounded-md hover:bg-panel-hover cursor-pointer">
                <input type="checkbox" checked={approved.includes(path)} onChange={(e) => toggle(path, e.target.checked)} className="mt-0.5 accent-accent" />
                <span className="min-w-0 text-xs font-mono text-fg [overflow-wrap:anywhere]">{path}</span>
                {gone.includes(path) && <span className="text-xs text-amber-300">non è più sul runner</span>}
              </label>
            </li>
          ))}
        </ul>
      )}
      {repos !== null && !loadError && rows.length === 0 && <p className="text-xs text-fg-muted">Nessun repository corrisponde.</p>}
      {error && (
        <p role="alert" className="text-xs text-rose-300 [overflow-wrap:anywhere]">
          {error}
        </p>
      )}
    </fieldset>
  );
};
