import React, { useEffect, useState } from 'react';
import { FolderKanban } from 'lucide-react';
import { listProjects, type ProjectSummary } from '../../api/projects';
import { navigate } from '../../hooks/useRoute';
import { formatRoute, isPlainClick, type Route } from '../../utils/route';

/**
 * Il progetto la cui conversazione è `threadId`, oppure `null`. Il dettaglio della conversazione non dice a quale progetto
 * appartiene: si confronta il `thread_id` con quello dell'elenco dei progetti (una sola GET a ogni cambio di conversazione).
 */
function useThreadProject(threadId: string | null): ProjectSummary | null {
  const [found, setFound] = useState<{ threadId: string; project: ProjectSummary } | null>(null);
  useEffect(() => {
    if (!threadId) return;
    let alive = true;
    listProjects()
      .then((list) => {
        const project = list.projects.find((p) => p.thread_id === threadId);
        if (alive) setFound(project ? { threadId, project } : null);
      })
      .catch(() => alive && setFound(null));
    return () => {
      alive = false;
    };
  }, [threadId]);
  return found && found.threadId === threadId ? found.project : null;
}

/** "Progetto: <titolo>" sotto l'intestazione della chat, col link alla pagina del progetto; niente se la conversazione non è di un progetto. */
export const ProjectThreadLabel: React.FC<{ threadId: string | null }> = ({ threadId }) => {
  const project = useThreadProject(threadId);
  if (!project) return null;
  const route: Route = { view: 'projects', slug: project.slug };
  return (
    <div className="px-3 sm:px-6 py-1.5 border-b border-border bg-panel/40 flex items-center gap-2 text-xs min-w-0 shrink-0">
      <FolderKanban size={13} className="text-fg-muted shrink-0" aria-hidden="true" />
      <a
        href={formatRoute(route)}
        onClick={(e) => {
          if (!isPlainClick(e)) return;
          e.preventDefault();
          navigate(route);
        }}
        className="text-fg hover:text-accent-text underline-offset-2 hover:underline min-w-0 truncate"
      >
        Progetto: {project.title}
      </a>
    </div>
  );
};
