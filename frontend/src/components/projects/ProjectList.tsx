import React, { useCallback, useEffect, useState } from 'react';
import { AlertTriangle, FolderGit2, Loader2, Plus } from 'lucide-react';
import { listProjects, phaseLabel, projectErrorMessage, type ProjectSummary, type ProjectsList } from '../../api/projects';
import { navigate } from '../../hooks/useRoute';
import { formatDate } from '../../utils/projectLabels';
import { formatRoute, isPlainClick, type Route } from '../../utils/route';
import { saveButtonClass } from '../settings/channels/channelStyles';
import { NewProjectForm } from './NewProjectForm';

export const PhaseBadge: React.FC<{ phase: string }> = ({ phase }) => (
  <span className="px-2 py-0.5 rounded-full text-xs font-medium border border-accent/40 bg-accent/10 text-accent-text w-fit">{phaseLabel(phase)}</span>
);

const ProjectCard: React.FC<{ project: ProjectSummary }> = ({ project }) => {
  const route: Route = { view: 'projects', slug: project.slug };
  return (
    <li className="rounded-xl border border-border bg-panel/60 hover:bg-panel-hover transition p-3 stack-y-2 min-w-0">
      <div className="flex flex-wrap items-center gap-2">
        <PhaseBadge phase={project.phase} />
        {project.tasks.active > 0 && (
          <span className="text-xs text-fg-muted">
            {project.tasks.active} {project.tasks.active === 1 ? 'lavoro in corso' : 'lavori in corso'}
          </span>
        )}
      </div>
      <a
        href={formatRoute(route)}
        onClick={(e) => {
          if (!isPlainClick(e)) return;
          e.preventDefault();
          navigate(route);
        }}
        className="block text-sm font-semibold text-fg hover:text-accent-text underline-offset-2 hover:underline [overflow-wrap:anywhere]"
      >
        {project.title}
      </a>
      <p className="text-xs text-fg-muted flex flex-wrap items-center gap-x-3 gap-y-1">
        {project.code_repo && (
          <span className="inline-flex items-center gap-1 font-mono [overflow-wrap:anywhere]">
            <FolderGit2 size={12} aria-hidden="true" /> {project.code_repo}
          </span>
        )}
        <span>Aggiornato il {formatDate(project.updated_at)}</span>
      </p>
    </li>
  );
};

/** L'elenco dei progetti: una scheda ciascuno e il modulo "Nuovo progetto". */
export const ProjectList: React.FC = () => {
  const [data, setData] = useState<ProjectsList | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [formOpen, setFormOpen] = useState(false);

  const load = useCallback(async () => {
    try {
      setData(await listProjects());
      setError(null);
    } catch (err) {
      setError(projectErrorMessage(err, 'Progetti non caricati'));
    }
  }, []);
  useEffect(() => {
    void load();
  }, [load]);

  if (!data && !error) {
    return (
      <p className="flex items-center gap-2 text-xs text-fg-muted">
        <Loader2 size={14} className="animate-spin" aria-hidden="true" /> Carico i progetti...
      </p>
    );
  }
  const available = data?.available === true;
  const projects = data?.projects ?? [];

  return (
    <div className="stack-y-4">
      {error && (
        <p role="alert" className="text-xs text-rose-300 [overflow-wrap:anywhere]">
          {error}
        </p>
      )}
      {data && !available && (
        <div role="status" className="flex items-start gap-2 rounded-xl border border-amber-500/40 bg-amber-500/10 p-3 text-xs text-amber-200">
          <AlertTriangle size={14} className="shrink-0 mt-0.5" aria-hidden="true" />
          <p className="[overflow-wrap:anywhere]">
            I progetti non sono disponibili{data.reason ? `: ${data.reason}` : ''}. Controlla gli agenti esterni e il repository dei progetti in Impostazioni › Task: i progetti già
            registrati restano qui sotto, i file no.
          </p>
        </div>
      )}
      {data && available && !formOpen && (
        <button type="button" onClick={() => setFormOpen(true)} className={saveButtonClass}>
          <Plus size={12} aria-hidden="true" /> Nuovo progetto
        </button>
      )}
      {formOpen && (
        <NewProjectForm
          onCancel={() => setFormOpen(false)}
          onCreated={(project) => {
            setFormOpen(false);
            navigate({ view: 'projects', slug: project.slug });
          }}
        />
      )}
      {data && projects.length === 0 && <p className="text-xs text-fg-muted">Nessun progetto{available ? ': creane uno con "Nuovo progetto".' : '.'}</p>}
      {projects.length > 0 && (
        <ul aria-label="Progetti" className="grid gap-2 grid-cols-1 md:grid-cols-2 xl:grid-cols-3">
          {projects.map((p) => (
            <ProjectCard key={p.slug} project={p} />
          ))}
        </ul>
      )}
    </div>
  );
};
