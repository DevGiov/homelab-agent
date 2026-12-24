import React, { useEffect, useId, useMemo, useState } from 'react';
import { Loader2, Send } from 'lucide-react';
import {
  CLI_NAMES,
  EXTERNAL_REQUEST_MAX,
  createExternalTask,
  externalErrorMessage,
  flowDenied,
  getExecutorRepos,
  type ExecutorRepo,
  type ExecutorsInfo,
} from '../../api/executors';
import type { TaskSummary } from '../../api/tasks';
import { useConfirm } from '../../hooks/useConfirm';
import { formatApiError } from '../../utils/error';
import { ConfirmDialog } from '../ConfirmDialog';
import { inputClass, labelClass } from '../settings/providers/providerStyles';
import { saveButtonClass, secondaryButtonClass } from '../settings/channels/channelStyles';

interface Props {
  info: ExecutorsInfo;
  /** La conversazione aperta, se c'è: altrimenti il backend ne crea una. */
  threadId: string | null;
  onCreated: (task: TaskSummary) => void;
  onCancel: () => void;
  /** Lo slug di un progetto (T4a): il lavoro ne usa la cartella come contesto. */
  project?: string;
  /** Le modalità della conversazione da cui parte il lavoro. */
  isolated?: boolean;
  clean?: boolean;
  /** Il repository da proporre (per un progetto, quello di codice collegato) al posto dell'ultimo usato. */
  defaultRepo?: string | null;
}

/** Modulo "Nuovo lavoro esterno": agente, repository (con ricerca) e richiesta. */
// L'ultimo repository usato (solo una comodità di questo browser): la prima volta si sceglie a mano
const LAST_REPO_KEY = 'externalTask.lastRepo';
const readLastRepo = () => {
  try {
    return localStorage.getItem(LAST_REPO_KEY) ?? '';
  } catch {
    return '';
  }
};
const saveLastRepo = (path: string) => {
  try {
    localStorage.setItem(LAST_REPO_KEY, path);
  } catch {
    /* senza storage si sceglie ogni volta */
  }
};

export const ExternalTaskForm: React.FC<Props> = ({ info, threadId, onCreated, onCancel, project, defaultRepo, isolated, clean }) => {
  const id = useId();
  const { confirm, dialog } = useConfirm();
  const clis = useMemo(() => info.clis.filter((c) => c.enabled && c.available), [info]);
  const [cli, setCli] = useState<string>(clis[0]?.id ?? '');
  const [repos, setRepos] = useState<ExecutorRepo[] | null>(null);
  const [reposError, setReposError] = useState<string | null>(null);
  const [filter, setFilter] = useState('');
  const [repo, setRepo] = useState(() => defaultRepo || readLastRepo());
  const [request, setRequest] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    getExecutorRepos()
      .then((r) => alive && setRepos(r.repos))
      .catch((err) => alive && (setReposError(externalErrorMessage(err)), setRepos([])));
    return () => {
      alive = false;
    };
  }, []);

  const filtered = useMemo(() => {
    const q = filter.trim().toLowerCase();
    return (repos ?? []).filter((r) => r.path.toLowerCase().includes(q));
  }, [repos, filter]);
  // Nessun repository preso a caso: quello scelto (o l'ultimo usato), oppure il primo che corrisponde alla ricerca
  const chosenRepo = filtered.some((r) => r.path === repo) ? repo : filter.trim() ? filtered[0]?.path ?? '' : '';
  const text = request.trim();
  const canSend = !busy && cli !== '' && chosenRepo !== '' && text.length > 0 && request.length <= EXTERNAL_REQUEST_MAX;

  const submit = async (allowExit: boolean) => {
    setBusy(true);
    setError(null);
    try {
      const created = await createExternalTask({
        thread_id: threadId,
        cli,
        repo: chosenRepo,
        request: text,
        ...(project ? { project } : {}),
        ...(allowExit ? { allow_exit: true } : {}),
        ...(isolated ? { isolated } : {}),
        ...(clean ? { clean } : {}),
      });
      saveLastRepo(chosenRepo);
      onCreated(created);
    } catch (err) {
      const denied = flowDenied(err);
      if (denied?.canOverride && !allowExit) {
        const ok = await confirm({ message: denied.message, confirmLabel: 'Invia lo stesso' });
        if (ok) {
          await submit(true);
          return;
        }
      } else if (denied) {
        setError(denied.message);
      } else {
        setError(externalErrorMessage(err) || formatApiError(err));
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <form
      aria-label="Nuovo lavoro esterno"
      onSubmit={(e) => {
        e.preventDefault();
        if (canSend) void submit(false);
      }}
      className="rounded-xl border border-border bg-bg/40 p-3 stack-y-3"
    >
      <ConfirmDialog {...dialog} />
      <div className="stack-y-1">
        <label htmlFor={`${id}-cli`} className={labelClass}>
          Agente
        </label>
        <select id={`${id}-cli`} value={cli} onChange={(e) => setCli(e.target.value)} disabled={busy} className={`${inputClass} cursor-pointer`}>
          {clis.map((c) => (
            <option key={c.id} value={c.id} className="bg-panel text-fg">
              {CLI_NAMES[c.id] ?? c.name}
            </option>
          ))}
        </select>
        {clis.length === 0 && <p className="text-xs text-amber-300">Nessun agente è acceso e disponibile sul runner.</p>}
      </div>

      <div className="stack-y-1">
        <label htmlFor={`${id}-filter`} className={labelClass}>
          Repository
        </label>
        <input
          id={`${id}-filter`}
          type="text"
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
          disabled={busy}
          placeholder="Cerca un repository"
          aria-label="Cerca un repository"
          className={`${inputClass} font-mono`}
        />
        <select
          aria-label="Repository"
          value={chosenRepo}
          onChange={(e) => setRepo(e.target.value)}
          disabled={busy || filtered.length === 0}
          className={`${inputClass} font-mono cursor-pointer`}
        >
          {chosenRepo === '' && (
            <option value="" disabled className="bg-panel text-fg">
              Scegli un repository
            </option>
          )}
          {filtered.map((r) => (
            <option key={r.path} value={r.path} className="bg-panel text-fg">
              {r.path}
            </option>
          ))}
        </select>
        {repos === null && (
          <p className="flex items-center gap-1.5 text-xs text-fg-muted">
            <Loader2 size={12} className="animate-spin" aria-hidden="true" /> Carico i repository...
          </p>
        )}
        {reposError && (
          <p role="alert" className="text-xs text-rose-300">
            {reposError}
          </p>
        )}
        {repos !== null && !reposError && filtered.length === 0 && <p className="text-xs text-fg-muted">Nessun repository corrisponde.</p>}
      </div>

      <div className="stack-y-1">
        <label htmlFor={`${id}-request`} className={labelClass}>
          Richiesta
        </label>
        <textarea
          id={`${id}-request`}
          value={request}
          onChange={(e) => setRequest(e.target.value)}
          disabled={busy}
          rows={4}
          maxLength={EXTERNAL_REQUEST_MAX}
          placeholder="Cosa deve fare l'agente nel repository"
          className={`${inputClass} resize-y`}
        />
        <p className="text-xs text-fg-muted">
          {request.length}/{EXTERNAL_REQUEST_MAX}. L'agente lavora su un ramo nuovo: niente tocca il ramo principale.
        </p>
      </div>

      {error && (
        <p role="alert" className="text-xs text-rose-300 [overflow-wrap:anywhere]">
          {error}
        </p>
      )}

      <div className="flex flex-wrap items-center gap-2">
        <button type="submit" disabled={!canSend} className={saveButtonClass}>
          {busy ? <Loader2 size={12} className="animate-spin" aria-hidden="true" /> : <Send size={12} aria-hidden="true" />} Avvia il lavoro
        </button>
        <button type="button" onClick={onCancel} disabled={busy} className={secondaryButtonClass}>
          Chiudi
        </button>
      </div>
    </form>
  );
};
