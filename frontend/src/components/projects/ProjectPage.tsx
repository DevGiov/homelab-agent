import React, { useCallback, useEffect, useId, useState } from 'react';
import { ArrowLeft, Check, FolderGit2, Loader2, MessagesSquare, Pencil, Plus, Square, Trash2, X } from 'lucide-react';
import { getExecutorRepos, type ExecutorRepo } from '../../api/executors';
import { errorCode } from '../../api/http';
import {
  CARD_PATH,
  PHASE_LABELS,
  TITLE_MAX,
  approveMessage,
  approveProject,
  cardTemplate,
  createProjectThread,
  deleteProject,
  getApproveCheck,
  getProject,
  listProjects,
  patchProject,
  projectErrorMessage,
  retryProjectItem,
  skipProjectItem,
  stopProject,
  type ProjectItem,
  type ProjectDetail,
  type ProjectPhase,
} from '../../api/projects';
import { useBranches } from '../../hooks/useBranches';
import { useConfirm } from '../../hooks/useConfirm';
import { useExecutors } from '../../hooks/useExecutors';
import { navigate } from '../../hooks/useRoute';
import { formatDate } from '../../utils/projectLabels';
import { formatRoute, isPlainClick, type Route } from '../../utils/route';
import { ConfirmDialog } from '../ConfirmDialog';
import { saveButtonClass, secondaryButtonClass } from '../settings/channels/channelStyles';
import { inputClass, labelClass } from '../settings/providers/providerStyles';
import { ExternalTaskForm } from '../tasks/ExternalTaskForm';
import { TaskRow } from '../tasks/TasksPanel';
import { ContinueDialog } from './ContinueDialog';
import { ProjectBranches } from './ProjectBranches';
import { PhaseBadge } from './ProjectList';
import { PhaseBar } from './PhaseBar';
import { ProjectEvents } from './ProjectEvents';
import { ProjectFiles } from './ProjectFiles';
import { ProjectPlan } from './ProjectPlan';
import { WorkStatus } from './WorkStatus';

const LIST_ROUTE: Route = { view: 'projects', slug: null };
/** Ogni quanto si rilegge il progetto mentre i lavori girano (fasi "In esecuzione" e "Verifica" possono cambiare da sole). */
const REFRESH_MS = 5000;

const dangerButtonClass =
  'flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-rose-500/40 text-rose-300 hover:bg-rose-500/10 text-xs cursor-pointer disabled:opacity-50';

/** Perché il progetto non si è eliminato. */
const deleteErrorMessage = (err: unknown): string => {
  const code = errorCode(err);
  if (code === 'items_running') return 'Ci sono lavori in corso: fermali prima di eliminare il progetto.';
  if (code === 'runner_unreachable') return 'Il runner non risponde: il progetto non è stato eliminato.';
  return projectErrorMessage(err, 'Progetto non eliminato');
};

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
  const executors = useExecutors();
  // La finestra "Continua con un agente": `from` è il ramo scelto dall'elenco
  const [continuing, setContinuing] = useState<{ from: string | null } | null>(null);
  const [started, setStarted] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  // Il ramo della scheda cambia a fine lavoro: l'elenco dei rami si rilegge, altrimenti quello nuovo mancherebbe
  const branches = useBranches(executors?.ready ? project?.code_repo ?? null : null, project?.card?.branch ?? '');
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
    // Senza l'elenco dei repository il collegamento resta in sola lettura
    getExecutorRepos().then((r) => alive && setRepos(r.repos)).catch(() => {});
    // Il repository dei progetti: quello proposto per un lavoro quando il progetto non ha un repository di codice
    listProjects().then((l) => alive && setProjectsRepo(l.repo ?? null)).catch(() => {});
    return () => {
      alive = false;
    };
  }, []);

  // Si rilegge mentre i lavori del piano girano, o mentre il lavoro è in mano a un agente sul server
  const live = project?.phase === 'running' || project?.card?.holder === 'server';
  useEffect(() => {
    if (!live) return;
    const timer = setInterval(() => void load(), REFRESH_MS);
    return () => clearInterval(timer);
  }, [live, load]);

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

  /** "Approva il piano": la finestra riassume cosa parte (`approve-check`) e conferma solo l'utente; `PATCH` non dà più "Approvato" né "In esecuzione". */
  const approve = async () => {
    let check;
    try {
      check = await getApproveCheck(slug);
    } catch (err) {
      setActionError(projectErrorMessage(err, 'Controllo del piano non riuscito'));
      return;
    }
    const ok = await confirm({
      title: 'Approva il piano',
      message: approveMessage(check),
      confirmLabel: check.items > 0 ? 'Approva e avvia' : 'Approva',
    });
    if (ok) await act(() => approveProject(slug), 'Piano non approvato');
  };

  const move = async (to: ProjectPhase) => {
    if (to === 'approved' || to === 'running') return approve();
    await act(() => patchProject(slug, { phase: to }), `Fase non cambiata (${PHASE_LABELS[to]})`);
  };

  const stop = async () => {
    const ok = await confirm({
      title: "Ferma l'esecuzione",
      message: 'I lavori in corso vengono annullati e il progetto torna "Approvato". Per ripartire usa "Avvia il piano".',
      confirmLabel: 'Ferma',
    });
    if (ok) await act(() => stopProject(slug), 'Esecuzione non fermata');
  };

  const skip = async (item: ProjectItem) => {
    const ok = await confirm({
      title: 'Salta il lavoro',
      message: `Salto "${item.title}"? I lavori che ne dipendono potranno partire senza.`,
      confirmLabel: 'Salta',
    });
    if (ok) await act(() => skipProjectItem(slug, item.id), 'Lavoro non saltato');
  };

  const openThread = async () => {
    setBusy(true);
    setActionError(null);
    try {
      const { thread_id } = await createProjectThread(slug);
      navigate({ view: 'chat', threadId: thread_id });
    } catch (err) {
      setActionError(projectErrorMessage(err, 'Conversazione non aperta'));
    } finally {
      setBusy(false);
    }
  };

  const remove = async (title: string) => {
    const ok = await confirm({
      title: `Eliminare il progetto "${title}"?`,
      message:
        'Spariscono il progetto, la sua cartella (brief, scheda e altri file), il piano e la cronologia.\nRestano la conversazione, i lavori già fatti, il repository di codice con i suoi rami e le vecchie versioni dei file nella storia di git.',
      confirmLabel: 'Elimina',
    });
    if (!ok) return;
    setBusy(true);
    setDeleteError(null);
    try {
      await deleteProject(slug);
      navigate(LIST_ROUTE);
    } catch (err) {
      setDeleteError(deleteErrorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  const openContinue = (from: string | null) => {
    setStarted(false);
    setContinuing({ from });
  };

  const showTask = (taskId: string) => {
    const el = document.getElementById(`task-${taskId}`);
    if (!el) return;
    el.scrollIntoView?.({ block: 'center' });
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
        <div className="flex flex-wrap items-center gap-2">
          <button type="button" onClick={() => void openThread()} disabled={busy} className={secondaryButtonClass}>
            <MessagesSquare size={12} aria-hidden="true" /> Conversazione del progetto
          </button>
          {project.phase === 'running' && (
            <button type="button" onClick={() => void stop()} disabled={busy} className={secondaryButtonClass}>
              <Square size={12} aria-hidden="true" /> Ferma l'esecuzione
            </button>
          )}
        </div>
        {actionError && (
          <p role="alert" className="text-xs text-rose-300 [overflow-wrap:anywhere]">
            {actionError}
          </p>
        )}
      </header>

      <div className="stack-y-2">
        <WorkStatus project={project} ready={!!executors?.ready} onContinue={() => openContinue(null)} />
        {started && (
          <p role="status" className="text-xs text-emerald-300">
            Lavoro avviato: lo trovi fra i lavori del progetto.
          </p>
        )}
      </div>
      {continuing && executors && (
        <ContinueDialog
          project={project}
          info={executors}
          branches={branches}
          from={continuing.from}
          onClose={() => setContinuing(null)}
          onStarted={() => {
            setContinuing(null);
            setStarted(true);
            void load();
          }}
        />
      )}

      <PhaseBar
        phase={project.phase}
        busy={busy}
        itemCount={project.items.length}
        runningItems={project.items.filter((i) => i.status === 'running').length}
        onMove={(to) => void move(to)}
      />

      <ProjectPlan
        items={project.items}
        actionable={project.phase === 'running' || project.phase === 'verify'}
        busy={busy}
        taskIds={new Set(project.tasks.map((t) => t.task_id))}
        waitingTaskIds={new Set(project.tasks.filter((t) => t.status === 'input_required').map((t) => t.task_id))}
        onOpenThread={() => void openThread()}
        onRetry={(item) => void act(() => retryProjectItem(slug, item.id), 'Lavoro non ripreso')}
        onSkip={(item) => void skip(item)}
        onShowTask={showTask}
      />

      <ProjectFiles
        slug={slug}
        files={project.files}
        filesError={project.files_error}
        onSaved={() => void load()}
        only={{ path: CARD_PATH, title: 'Scheda', template: () => cardTemplate(project) }}
      />

      {executors?.ready && project.code_repo && <ProjectBranches branches={branches} onContinue={openContinue} />}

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

      <div className="border-t border-border pt-3 stack-y-2">
        <button type="button" onClick={() => void remove(project.title)} disabled={busy} className={dangerButtonClass}>
          <Trash2 size={12} aria-hidden="true" /> Elimina il progetto
        </button>
        {deleteError && (
          <p role="alert" className="text-xs text-rose-300 [overflow-wrap:anywhere]">
            {deleteError}
          </p>
        )}
      </div>
    </div>
  );
};
