import React, { useCallback, useEffect, useId, useState } from 'react';
import { ArrowLeft, Check, FolderGit2, Loader2, Pencil, Plus, X } from 'lucide-react';
import { getExecutorRepos, getExecutors, type ExecutorRepo, type ExecutorsInfo } from '../../api/executors';
import {
  PHASE_LABELS,
  TITLE_MAX,
  approveProject,
  getProject,
  listProjects,
  patchProject,
  projectErrorMessage,
  type ProjectDetail,
  type ProjectPhase,
} from '../../api/projects';
import { useConfirm } from '../../hooks/useConfirm';
import { navigate } from '../../hooks/useRoute';
import { formatDate } from '../../utils/projectLabels';
import { formatRoute, isPlainClick, type Route } from '../../utils/route';
import { ConfirmDialog } from '../ConfirmDialog';
import { saveButtonClass, secondaryButtonClass } from '../settings/channels/channelStyles';
import { inputClass, labelClass } from '../settings/providers/providerStyles';
import { ExternalTaskForm } from '../tasks/ExternalTaskForm';
import { TaskRow } from '../tasks/TasksPanel';
import { PhaseBadge } from './ProjectList';
import { PhaseBar } from './PhaseBar';
import { ProjectEvents } from './ProjectEvents';
import { ProjectFiles } from './ProjectFiles';

const LIST_ROUTE: Route = { view: 'projects', slug: null };

/** Titolo del progetto, modificabile in linea: Invio salva, Esc annulla. */
const TitleEditor: React.FC<{ title: string; onSave: (title: string) => Promise<boolean> }> = ({ title, onSave }) => {
  const id = useId();
  const [editing, setEditing] = useState(false);
  const [value, setValue] = useState(title);
  const [busy, setBusy] = useState(false);
  const trimmed = value.trim();

  const commit = async () => {
    if (trimmed === title) return setEditing(false);
    if (!trimmed) return;
    setBusy(true);
    const ok = await onSave(trimmed);
    setBusy(false);
    if (ok) setEditing(false);
  };

  if (!editing) {
    return (
      <div className="flex items-start gap-2 min-w-0">
        <h3 className="text-base sm:text-lg font-semibold text-fg [overflow-wrap:anywhere]">{title}</h3>
        <button
          type="button"
          onClick={() => {
            setValue(title);
            setEditing(true);
          }}
          aria-label="Modifica il titolo"
          className="p-1.5 rounded-lg text-fg-muted hover:text-fg hover:bg-panel-hover shrink-0 cursor-pointer"
        >
          <Pencil size={14} aria-hidden="true" />
        </button>
      </div>
    );
  }
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        void commit();
      }}
      className="flex flex-wrap items-end gap-2"
    >
      <div className="flex-1 min-w-48 stack-y-1">
        <label htmlFor={id} className={labelClass}>
          Titolo del progetto
        </label>
        <input
          id={id}
          type="text"
          value={value}
          maxLength={TITLE_MAX}
          disabled={busy}
          autoFocus
          onChange={(e) => setValue(e.target.value)}
          onKeyDown={(e) => e.key === 'Escape' && setEditing(false)}
          className={inputClass}
        />
      </div>
      <button type="submit" disabled={busy || !trimmed} className={saveButtonClass}>
        <Check size={12} aria-hidden="true" /> Salva il titolo
      </button>
      <button type="button" onClick={() => setEditing(false)} disabled={busy} className={secondaryButtonClass}>
        <X size={12} aria-hidden="true" /> Annulla
      </button>
    </form>
  );
};

/** Un progetto: intestazione, fasi, file, lavori e ultimi eventi. */
export const ProjectPage: React.FC<{ slug: string }> = ({ slug }) => {
  const id = useId();
  const { confirm, dialog } = useConfirm();
  const [project, setProject] = useState<ProjectDetail | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [executors, setExecutors] = useState<ExecutorsInfo | null>(null);
  const [repos, setRepos] = useState<ExecutorRepo[]>([]);
  const [projectsRepo, setProjectsRepo] = useState<string | null>(null);
  const [formOpen, setFormOpen] = useState(false);

  // Rilegge il progetto senza scartare quello mostrato: il testo che si sta scrivendo nei file non si perde
  const load = useCallback(async () => {
    try {
      setProject(await getProject(slug));
      setLoadError(null);
    } catch (err) {
      setLoadError(projectErrorMessage(err, 'Progetto non caricato'));
    }
  }, [slug]);

  useEffect(() => {
    setProject(null);
    setLoadError(null);
    setFormOpen(false);
    void load();
  }, [load]);

  useEffect(() => {
    let alive = true;
    // Senza gli agenti esterni pronti il pulsante dei lavori non compare; senza l'elenco dei repository il collegamento resta in sola lettura
    getExecutors().then((info) => alive && setExecutors(info)).catch(() => {});
    getExecutorRepos().then((r) => alive && setRepos(r.repos)).catch(() => {});
    // Il repository dei progetti: quello proposto per un lavoro quando il progetto non ha un repository di codice
    listProjects().then((l) => alive && setProjectsRepo(l.repo ?? null)).catch(() => {});
    return () => {
      alive = false;
    };
  }, []);

  const act = async (run: () => Promise<unknown>, failure: string): Promise<boolean> => {
    setBusy(true);
    setActionError(null);
    try {
      await run();
      await load();
      return true;
    } catch (err) {
      setActionError(projectErrorMessage(err, failure));
      return false;
    } finally {
      setBusy(false);
    }
  };

  const move = async (to: ProjectPhase) => {
    if (to === 'approved') {
      // Solo l'utente dà "Approvato", dopo una conferma: `PATCH` risponde `use_approve`
      const ok = await confirm({
        message: 'Approvo il piano? Da qui gli agenti possono cominciare a eseguirlo.',
        confirmLabel: 'Approva il piano',
      });
      if (ok) await act(() => approveProject(slug), 'Piano non approvato');
      return;
    }
    await act(() => patchProject(slug, { phase: to }), `Fase non cambiata (${PHASE_LABELS[to]})`);
  };

  const backRoute = formatRoute(LIST_ROUTE);
  const back = (
    <a
      href={backRoute}
      onClick={(e) => {
        if (!isPlainClick(e)) return;
        e.preventDefault();
        navigate(LIST_ROUTE);
      }}
      className="inline-flex items-center gap-1 text-xs text-fg-muted hover:text-fg w-fit"
    >
      <ArrowLeft size={12} aria-hidden="true" /> Tutti i progetti
    </a>
  );

  if (!project) {
    return (
      <div className="stack-y-3">
        {back}
        {loadError ? (
          <p role="alert" className="text-xs text-rose-300 [overflow-wrap:anywhere]">
            {loadError}
          </p>
        ) : (
          <p className="flex items-center gap-2 text-xs text-fg-muted">
            <Loader2 size={14} className="animate-spin" aria-hidden="true" /> Carico il progetto...
          </p>
        )}
      </div>
    );
  }

  const changeRepo = (path: string) => {
    const repo = repos.find((r) => r.path === path);
    void act(() => patchProject(slug, { code_repo: repo?.path ?? null, code_branch: repo?.branch ?? null }), 'Repository non collegato');
  };
  const known = project.code_repo === null || repos.some((r) => r.path === project.code_repo);

  return (
    <div className="stack-y-5">
      <ConfirmDialog {...dialog} />
      {back}
      <header className="stack-y-2">
        <TitleEditor title={project.title} onSave={(title) => act(() => patchProject(slug, { title }), 'Titolo non salvato')} />
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2 text-xs text-fg-muted">
          <PhaseBadge phase={project.phase} />
          <span className="font-mono">{project.slug}</span>
          <span>Creato il {formatDate(project.created_at)}</span>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <FolderGit2 size={14} className="text-fg-muted shrink-0" aria-hidden="true" />
          <label htmlFor={`${id}-repo`} className="text-xs text-fg-muted">
            Repository di codice
          </label>
          <select
            id={`${id}-repo`}
            value={project.code_repo ?? ''}
            disabled={busy || repos.length === 0}
            onChange={(e) => changeRepo(e.target.value)}
            className={`${inputClass} sm:max-w-sm font-mono cursor-pointer`}
          >
            <option value="" className="bg-panel text-fg">
              Nessuno
            </option>
            {!known && project.code_repo && (
              <option value={project.code_repo} className="bg-panel text-fg">
                {project.code_repo}
              </option>
            )}
            {repos.map((r) => (
              <option key={r.path} value={r.path} className="bg-panel text-fg">
                {r.path}
              </option>
            ))}
          </select>
        </div>
        {actionError && (
          <p role="alert" className="text-xs text-rose-300 [overflow-wrap:anywhere]">
            {actionError}
          </p>
        )}
      </header>

      <PhaseBar phase={project.phase} busy={busy} onMove={(to) => void move(to)} />

      <ProjectFiles slug={slug} files={project.files} filesError={project.files_error} onSaved={() => void load()} />

      <section aria-label="Lavori del progetto" className="stack-y-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-xs font-semibold text-fg-muted uppercase tracking-wide">Lavori</h3>
          {executors?.ready && !formOpen && (
            <button type="button" onClick={() => setFormOpen(true)} className={secondaryButtonClass}>
              <Plus size={12} aria-hidden="true" /> Nuovo lavoro esterno
            </button>
          )}
        </div>
        {executors?.ready && formOpen && (
          <ExternalTaskForm
            info={executors}
            threadId={null}
            project={slug}
            defaultRepo={project.code_repo ?? projectsRepo}
            onCancel={() => setFormOpen(false)}
            onCreated={() => {
              setFormOpen(false);
              void load();
            }}
          />
        )}
        {project.tasks.length === 0 ? (
          <p className="text-xs text-fg-muted">Nessun lavoro in questo progetto.</p>
        ) : (
          <ul className="stack-y-2">
            {project.tasks.map((t) => (
              <TaskRow key={t.task_id} task={t} onOpen={() => {}} onChanged={() => void load()} />
            ))}
          </ul>
        )}
      </section>

      <ProjectEvents events={project.events} />
    </div>
  );
};
