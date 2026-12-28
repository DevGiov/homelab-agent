import React, { useEffect, useId, useMemo, useState } from 'react';
import { Loader2, Send } from 'lucide-react';
import {
  EXTERNAL_REQUEST_MAX,
  createExternalTask,
  externalErrorMessage,
  getExecutorRepos,
  startErrorField,
  startWithConfirms,
  type ExecutorRepo,
  type ExecutorsInfo,
  type StartField,
} from '../../api/executors';
import type { TaskSummary } from '../../api/tasks';
import { useApprovedRepos, useBranches } from '../../hooks/useBranches';
import { useConfirm } from '../../hooks/useConfirm';
import { useModels } from '../../hooks/useModels';
import { branchOption } from '../../utils/branchLabels';
import { readLastCli, readLastRepo, saveLastCli, saveLastRepo } from '../../utils/externalPrefs';
import { ConfirmDialog } from '../ConfirmDialog';
import { inputClass, labelClass } from '../settings/providers/providerStyles';
import { saveButtonClass, secondaryButtonClass } from '../settings/channels/channelStyles';
import { BaseField, CliField, FieldError, ModelField, PublishField } from './StartFields';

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

/** Modulo "Nuovo lavoro esterno": agente (e modello, se è in casa), repository (con ricerca), ramo di partenza, richiesta e pubblicazione. */
export const ExternalTaskForm: React.FC<Props> = ({ info, threadId, onCreated, onCancel, project, defaultRepo, isolated, clean }) => {
  const id = useId();
  const { confirm, dialog } = useConfirm();
  const clis = useMemo(() => info.clis.filter((c) => c.enabled && c.available), [info]);
  const [cli, setCli] = useState<string>(readLastCli);
  // L'ultimo usato, se è ancora acceso; altrimenti il primo
  const chosenCli = clis.some((c) => c.id === cli) ? cli : clis[0]?.id ?? '';
  // Il modello si sceglie solo per una CLI che ce l'ha in casa
  const local = clis.some((c) => c.id === chosenCli && c.local);
  const models = useModels(local);
  const [model, setModel] = useState('');
  const chosenModel = local && models.data?.models.some((m) => m.name === model) ? model : '';
  const [repos, setRepos] = useState<ExecutorRepo[] | null>(null);
  const [reposError, setReposError] = useState<string | null>(null);
  const [filter, setFilter] = useState('');
  const [repo, setRepo] = useState(() => defaultRepo || readLastRepo());
  const [request, setRequest] = useState('');
  // Il ramo e la pubblicazione valgono per il repository con cui sono stati scelti
  const [base, setBase] = useState({ repo: '', ref: '' });
  const [publish, setPublish] = useState({ repo: '', on: false });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<{ field: StartField; message: string } | null>(null);
  const approved = useApprovedRepos();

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
  const branches = useBranches(chosenRepo || null);
  const baseRef = base.repo === chosenRepo ? base.ref : '';
  const isApproved = approved.includes(chosenRepo);
  const wantsPublish = !isApproved && publish.repo === chosenRepo && publish.on;
  const declared = repos?.find((r) => r.path === chosenRepo)?.branch;
  const baseOptions = [{ value: '', label: declared ? `Ramo principale (${declared})` : 'Ramo principale' }, ...(branches.data?.branches ?? []).map(branchOption)];
  const text = request.trim();
  const canSend = !busy && chosenCli !== '' && chosenRepo !== '' && text.length > 0 && request.length <= EXTERNAL_REQUEST_MAX;
  const errorFor = (field: StartField) => (error?.field === field ? error.message : null);

  const submit = async () => {
    setBusy(true);
    setError(null);
    try {
      const created = await startWithConfirms(
        (flags) =>
          createExternalTask({
            thread_id: threadId,
            cli: chosenCli,
            repo: chosenRepo,
            request: text,
            ...(project ? { project } : {}),
            ...(baseRef ? { base_ref: baseRef } : {}),
            ...(wantsPublish ? { publish: true } : {}),
            ...(chosenModel ? { model: chosenModel } : {}),
            ...flags,
            ...(isolated ? { isolated } : {}),
            ...(clean ? { clean } : {}),
          }),
        confirm,
      );
      if (!created) return;
      saveLastCli(chosenCli);
      saveLastRepo(chosenRepo);
      onCreated(created);
    } catch (err) {
      setError({ field: startErrorField(err), message: externalErrorMessage(err) });
    } finally {
      setBusy(false);
    }
  };

  return (
    <form
      aria-label="Nuovo lavoro esterno"
      onSubmit={(e) => {
        e.preventDefault();
        if (canSend) void submit();
      }}
      className="rounded-xl border border-border bg-bg/40 p-3 stack-y-3"
    >
      <ConfirmDialog {...dialog} />
      <CliField clis={clis} value={chosenCli} onChange={setCli} disabled={busy} error={errorFor('cli')} />
      {local && <ModelField models={models} value={chosenModel} onChange={setModel} disabled={busy} error={errorFor('model')} />}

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
        <FieldError>{errorFor('repo')}</FieldError>
      </div>

      {chosenRepo && (
        <BaseField
          options={baseOptions}
          value={baseRef}
          onChange={(ref) => setBase({ repo: chosenRepo, ref })}
          branches={branches}
          disabled={busy}
          error={errorFor('base')}
        />
      )}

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

      {chosenRepo && <PublishField approved={isApproved} checked={wantsPublish} onChange={(on) => setPublish({ repo: chosenRepo, on })} disabled={busy} />}

      <FieldError>{errorFor('form')}</FieldError>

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
