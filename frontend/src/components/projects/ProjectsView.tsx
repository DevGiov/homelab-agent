import React from 'react';
import { FolderKanban, Menu } from 'lucide-react';
import { ProjectList } from './ProjectList';
import { ProjectPage } from './ProjectPage';

interface Props {
  /** Lo slug nella URL: il progetto aperto, oppure l'elenco. */
  slug: string | null;
  onOpenMobileSidebar?: () => void;
}

/** Sezione "Progetti": un lavoro lungo ha un obiettivo, una cartella di contesto, un piano e dei lavori per gli agenti. */
export const ProjectsView: React.FC<Props> = ({ slug, onOpenMobileSidebar }) => (
  <div className="flex-1 min-w-0 flex flex-col h-full overflow-hidden bg-background">
    <div className="p-2.5 sm:p-3.5 border-b border-border bg-panel-header/40 backdrop-blur-md flex items-center gap-2 sm:gap-3 shrink-0">
      {onOpenMobileSidebar && (
        <button
          onClick={onOpenMobileSidebar}
          className="md:hidden p-1.5 text-fg-muted hover:text-fg hover:bg-panel rounded-lg transition shrink-0 cursor-pointer"
          title="Apri menu principale"
        >
          <Menu size={20} />
        </button>
      )}
      <div className="w-8 h-8 sm:w-9 sm:h-9 rounded-xl bg-accent/15 border border-accent/30 flex items-center justify-center text-accent-text shadow-xs shrink-0">
        <FolderKanban size={18} aria-hidden="true" />
      </div>
      <div className="min-w-0">
        <h2 className="font-semibold text-xs sm:text-sm sm:leading-5 text-fg leading-tight truncate">Progetti</h2>
        <p className="text-xs text-fg-muted mt-0.5 hidden md:block">Obiettivo, contesto e piano dei lavori lunghi</p>
      </div>
    </div>
    <div className="flex-1 min-w-0 overflow-y-auto overflow-x-hidden p-3 sm:p-5">
      <div className="max-w-5xl mx-auto min-w-0">{slug ? <ProjectPage key={slug} slug={slug} /> : <ProjectList />}</div>
    </div>
  </div>
);
