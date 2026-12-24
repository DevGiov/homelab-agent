import React from 'react';
import { FolderKanban, Menu } from 'lucide-react';
import { useOpenNotes } from '../../hooks/useOpenNotes';
import { navigate } from '../../hooks/useRoute';
import { formatRoute, isPlainClick, NOTES_ROUTE, viewRoute, type Route } from '../../utils/route';
import { NotesTab } from '../notes/NotesTab';
import { ProjectList } from './ProjectList';
import { ProjectPage } from './ProjectPage';

interface Props {
  /** Lo slug nella URL: il progetto aperto, oppure l'elenco. */
  slug: string | null;
  /** La scheda aperta quando non c'è un progetto: senza, l'elenco. */
  tab?: 'notes';
  onOpenConversation: (threadId: string) => void;
  onOpenMobileSidebar?: () => void;
}

/** Le due schede accanto: ognuna ha la sua URL, quindi sono link. */
const Tabs: React.FC<{ tab?: 'notes' }> = ({ tab }) => {
  const openNotes = useOpenNotes();
  const tabs: Array<{ label: string; route: Route; current: boolean; count?: number | null }> = [
    { label: 'Progetti', route: viewRoute('projects'), current: tab !== 'notes' },
    { label: 'Appunti', route: NOTES_ROUTE, current: tab === 'notes', count: openNotes },
  ];
  return (
    <nav aria-label="Sezioni dei progetti" className="flex gap-1 border-b border-border px-3 sm:px-4 shrink-0">
      {tabs.map(({ label, route, current, count }) => (
        <a
          key={label}
          href={formatRoute(route)}
          aria-current={current ? 'page' : undefined}
          onClick={(e) => {
            if (!isPlainClick(e)) return;
            e.preventDefault();
            navigate(route);
          }}
          className={`inline-flex items-center gap-1.5 min-h-10 px-3 text-xs font-semibold border-b-2 -mb-px ${current ? 'border-accent text-fg' : 'border-transparent text-fg-muted hover:text-fg'}`}
        >
          {label}
          {!!count && (
            <span className="min-w-5 px-1.5 rounded-full bg-accent/15 border border-accent/30 text-center tabular-nums text-accent-text">
              {count}
              <span className="sr-only"> aperti</span>
            </span>
          )}
        </a>
      ))}
    </nav>
  );
};

/** Sezione "Progetti": un lavoro lungo ha un obiettivo, una cartella di contesto, un piano e dei lavori per gli agenti. */
export const ProjectsView: React.FC<Props> = ({ slug, tab, onOpenConversation, onOpenMobileSidebar }) => (
  <div className="flex-1 min-w-0 flex flex-col h-full overflow-hidden bg-background">
    <div className="p-2.5 sm:p-3.5 border-b border-border bg-panel-header/40 backdrop-blur-md flex items-center gap-2 sm:gap-3 shrink-0">
      {onOpenMobileSidebar && (
        <button
          onClick={onOpenMobileSidebar}
          className="md:hidden min-h-10 min-w-10 flex items-center justify-center text-fg-muted hover:text-fg hover:bg-panel rounded-lg transition shrink-0 cursor-pointer"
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
    {!slug && <Tabs tab={tab} />}
    <div className="flex-1 min-w-0 overflow-y-auto overflow-x-hidden p-3 sm:p-5">
      <div className="max-w-5xl mx-auto min-w-0">
        {slug ? <ProjectPage key={slug} slug={slug} /> : tab === 'notes' ? <NotesTab onOpenConversation={onOpenConversation} /> : <ProjectList />}
      </div>
    </div>
  </div>
);
