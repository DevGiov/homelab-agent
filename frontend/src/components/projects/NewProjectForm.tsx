import React, { useEffect, useId, useState } from 'react';
import { Loader2, Plus } from 'lucide-react';
import { getExecutorRepos, type ExecutorRepo } from '../../api/executors';
import {
  GOAL_MAX,
  SLUG_PATTERN,
  TITLE_MAX,
  createProject,
  projectErrorMessage,
  slugFromTitle,
  withExitConfirm,
  type ProjectSummary,
} from '../../api/projects';
import { useConfirm } from '../../hooks/useConfirm';
import { ConfirmDialog } from '../ConfirmDialog';
import { saveButtonClass, secondaryButtonClass } from '../settings/channels/channelStyles';
import { inputClass, labelClass } from '../settings/providers/providerStyles';

interface Props {
  onCreated: (project: ProjectSummary) => void;
  onCancel: () => void;
}

/** Modulo "Nuovo progetto": titolo, nome breve (proposto dal titolo), obiettivo e repository di codice facoltativo. */
export const NewProjectForm: React.FC<Props> = ({ onCreated, onCancel }) => {
  const id = useId();
  const { confirm, dialog } = useConfirm();
  const [title, setTitle] = useState('');
  const [slug, setSlug] = useState('');
  // Dopo una modifica a mano il nome breve non segue più il titolo
  const [slugEdited, setSlugEdited] = useState(false);
  const [goal, setGoal] = useState('');
  const [repo, setRepo] = useState('');
  const [repos, setRepos] = useState<ExecutorRepo[] | null>(null);
  const [reposError, setReposError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    getExecutorRepos()
      .then((r) => alive && setRepos(r.repos))
      .catch((err) => alive && (setReposError(projectErrorMessage(err, 'Repository non caricati')), setRepos([])));
    return () => {
      alive = false;
    };
  }, []);

  const slugValid = SLUG_PATTERN.test(slug);
  const slugBad = slug !== '' && slugValid === false;
  const canSend = !busy && title.trim() !== '' && slugValid && title.length <= TITLE_MAX && goal.length <= GOAL_MAX;

  const submit = async () => {
    setBusy(true);
    setError(null);
    const chosen = repos?.find((r) => r.path === repo);
    try {
      const created = await withExitConfirm(
        (allowExit) =>
          createProject({
            title: title.trim(),
            slug,
            goal: goal.trim(),
            ...(chosen ? { code_repo: chosen.path, code_branch: chosen.branch } : {}),
            ...(allowExit ? { allow_exit: true } : {}),
          }),
        (message) => confirm({ message, confirmLabel: 'Invia lo stesso' }),
      );
      if (created) onCreated(created);
    } catch (err) {
      setError(projectErrorMessage(err, 'Progetto non creato'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <form
      aria-label="Nuovo progetto"
      onSubmit={(e) => {
        e.preventDefault();
        if (canSend) void submit();
      }}
      className="rounded-xl border border-border bg-panel/60 p-3 sm:p-4 stack-y-3"
    >
      <ConfirmDialog {...dialog} />
      <div className="stack-y-1">
        <label htmlFor={`${id}-title`} className={labelClass}>
          Titolo
        </label>
        <input
          id={`${id}-title`}
          type="text"
          value={title}
          maxLength={TITLE_MAX}
          disabled={busy}
          onChange={(e) => {
            setTitle(e.target.value);
            if (!slugEdited) setSlug(slugFromTitle(e.target.value));
          }}
          className={inputClass}
        />
      </div>

      <div className="stack-y-1">
        <label htmlFor={`${id}-slug`} className={labelClass}>
          Nome breve
        </label>
        <input
          id={`${id}-slug`}
          type="text"
          value={slug}
          disabled={busy}
          autoCapitalize="none"
          spellCheck={false}
          aria-invalid={slugBad}
          aria-describedby={`${id}-slug-hint`}
          onChange={(e) => {
            setSlug(e.target.value);
            setSlugEdited(true);
          }}
          className={`${inputClass} font-mono`}
        />
        <p id={`${id}-slug-hint`} className={`text-xs ${slugBad ? 'text-amber-300' : 'text-fg-muted'}`}>
          Dà il nome alla cartella del progetto: da 2 a 63 caratteri, minuscole, cifre e trattini, e comincia con una lettera o una cifra.
        </p>
      </div>

      <div className="stack-y-1">
        <label htmlFor={`${id}-goal`} className={labelClass}>
          Obiettivo
        </label>
        <textarea
          id={`${id}-goal`}
          value={goal}
          rows={4}
          maxLength={GOAL_MAX}
          disabled={busy}
          onChange={(e) => setGoal(e.target.value)}
          placeholder="Che cosa vuoi ottenere"
          className={`${inputClass} resize-y`}
        />
      </div>

      <div className="stack-y-1">
        <label htmlFor={`${id}-repo`} className={labelClass}>
          Repository di codice (facoltativo)
        </label>
        <select
          id={`${id}-repo`}
          value={repo}
          disabled={busy || repos === null}
          onChange={(e) => setRepo(e.target.value)}
          className={`${inputClass} font-mono cursor-pointer`}
        >
          <option value="" className="bg-panel text-fg">
            Nessuno
          </option>
          {(repos ?? []).map((r) => (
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
        {reposError && <p className="text-xs text-amber-300">{reposError}</p>}
      </div>

      {error && (
        <p role="alert" className="text-xs text-rose-300 [overflow-wrap:anywhere]">
          {error}
        </p>
      )}

      <div className="flex flex-wrap items-center gap-2">
        <button type="submit" disabled={!canSend} className={saveButtonClass}>
          {busy ? <Loader2 size={12} className="animate-spin" aria-hidden="true" /> : <Plus size={12} aria-hidden="true" />} Crea il progetto
        </button>
        <button type="button" onClick={onCancel} disabled={busy} className={secondaryButtonClass}>
          Chiudi
        </button>
      </div>
    </form>
  );
};
