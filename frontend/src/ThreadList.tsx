import React, { lazy, useState } from 'react';
import { useAssistantName } from './hooks/useAssistantName';
import type { ThreadItem } from './api/threads';
import {
  MessageSquare,
  Plus,
  Search,
  RefreshCw,
  Cpu,
  X,
  Trash2,
  AlertTriangle,
  Settings,
  Workflow,
  Calendar,
  Activity,
  Brain,
  FolderKanban,
  Inbox,
} from 'lucide-react';
import { LazyBoundary } from './components/LazyBoundary';
import { STATUS_BUTTON, STATUS_FILL } from './theme/statusFill';
import { activeModes, MODE_ICONS, MODE_NAMES } from './components/chat/memoryModes';
import { formatRoute, isPlainClick, VIEW_LABELS, viewRoute, type AppView } from './utils/route';

const VIEWS: Array<{ id: AppView; title: string; icon: typeof MessageSquare }> = [
  { id: 'chat', title: "Chat con l'Agente", icon: MessageSquare },
  { id: 'automations', title: 'Automazioni e Task Periodici', icon: Workflow },
  { id: 'projects', title: 'Progetti: obiettivo, contesto e piano di un lavoro lungo', icon: FolderKanban },
  { id: 'calendar', title: 'Calendario ed Eventi', icon: Calendar },
  { id: 'proposals', title: "Proposte: suggerimenti da accettare o scartare", icon: Inbox },
  { id: 'memory', title: "Memoria a lungo termine: fatti ed entità", icon: Brain },
  { id: 'metrics', title: 'Metriche di esecuzione e salute dei servizi', icon: Activity },
];

/** Link interno: il clic normale lo gestisce la pagina, quelli per una nuova scheda o finestra restano al browser. */
const onPlainClick = (action: () => void) => (e: React.MouseEvent<HTMLAnchorElement>) => {
  if (!isPlainClick(e)) return;
  e.preventDefault();
  action();
};

const SettingsModal = lazy(() =>
  import('./components/settings/SettingsModal').then((m) => ({ default: m.SettingsModal })),
);

interface ThreadListProps {
  threads: ThreadItem[];
  currentThreadId: string | null;
  onSelectThread: (threadId: string) => void;
  onNewThread: () => void;
  onDeleteThread: (threadId: string) => void;
  onDeleteAllThreads: () => void;
  onRefresh: () => void;
  isLoading: boolean;
  isBackendHealthy: boolean | null;
  onCloseMobile?: () => void;
  currentView?: AppView;
  onViewChange?: (view: AppView) => void;
  /** URL di ogni vista, per aprirla anche in un'altra scheda; senza, l'ingresso della vista. */
  viewHref?: (view: AppView) => string;
  /** Proposte in attesa di una decisione, per il numero sulla loro voce. */
  pendingProposals?: number;
  /** Messaggi degli avvisi non ancora visti, per il numero su Automazioni. */
  unreadWatches?: number;
}

export const ThreadList: React.FC<ThreadListProps> = ({
  threads,
  currentThreadId,
  onSelectThread,
  onNewThread,
  onDeleteThread,
  onDeleteAllThreads,
  onRefresh,
  isLoading,
  isBackendHealthy,
  onCloseMobile,
  currentView = 'chat',
  onViewChange,
  viewHref = (view) => formatRoute(viewRoute(view)),
  pendingProposals = 0,
  unreadWatches = 0,
}) => {
  const appName = useAssistantName();
  const counts: Partial<Record<AppView, { value: number; what: string }>> = {
    proposals: { value: pendingProposals, what: 'in attesa' },
    automations: { value: unreadWatches, what: 'avvisi nuovi' },
  };
  const [searchTerm, setSearchTerm] = useState('');
  const [showConfirmClearAll, setShowConfirmClearAll] = useState(false);
  const [isSettingsOpen, setIsSettingsOpen] = useState(false);

  const filteredThreads = threads.filter(t => 
    (t.title && t.title.toLowerCase().includes(searchTerm.toLowerCase())) ||
    t.thread_id.toLowerCase().includes(searchTerm.toLowerCase()) ||
    (t.last_message && t.last_message.toLowerCase().includes(searchTerm.toLowerCase()))
  );

  const handleSelect = (id: string) => {
    onSelectThread(id);
    if (onCloseMobile) onCloseMobile();
  };

  const handleCreateNew = () => {
    onNewThread();
    if (onCloseMobile) onCloseMobile();
  };

  const handleConfirmClearAll = () => {
    onDeleteAllThreads();
    setShowConfirmClearAll(false);
  };

  return (
    <aside aria-label="Barra laterale" className="w-80 glass-panel border-r border-border flex flex-col h-full shrink-0 relative transition-all duration-300">
      {/* App Header */}
      <div className="p-4 border-b border-border flex items-center justify-between">
        <div className="flex items-center gap-2.5">
          <div className="w-8 h-8 rounded-lg bg-accent/15 border border-accent/30 flex items-center justify-center text-accent-text shadow-xs shadow-accent/15">
            <Cpu size={18} />
          </div>
          <div>
            <p className="font-semibold text-sm text-fg leading-tight truncate">{appName}</p>
            <div className="flex items-center gap-1.5 mt-0.5">
              <span className={`w-2 h-2 rounded-full ${isBackendHealthy === true ? 'bg-emerald-400 animate-pulse' : isBackendHealthy === false ? 'bg-rose-500' : 'bg-amber-400'}`}></span>
              <span role="status" className="text-xs text-fg-muted">
                {isBackendHealthy === true ? 'API connessa' : isBackendHealthy === false ? 'API offline' : 'Connessione...'}
              </span>
            </div>
          </div>
        </div>

        <div className="flex items-center gap-1">
          <button
            onClick={() => setIsSettingsOpen(true)}
            className="p-1.5 text-fg-muted hover:text-fg hover:bg-panel rounded-md transition cursor-pointer"
            title="Impostazioni (API key, Temi, Memorie)"
          >
            <Settings size={15} />
          </button>
          {threads.length > 0 && (
            <button
              onClick={() => setShowConfirmClearAll(true)}
              className="p-1.5 text-fg-muted hover:text-rose-400 hover:bg-panel rounded-md transition cursor-pointer"
              title="Elimina tutte le conversazioni"
            >
              <Trash2 size={15} />
            </button>
          )}
          <button
            onClick={onRefresh}
            disabled={isLoading}
            className="p-1.5 text-fg-muted hover:text-fg hover:bg-panel rounded-md transition cursor-pointer"
            title="Aggiorna le conversazioni"
          >
            <RefreshCw size={15} className={isLoading ? 'animate-spin' : ''} />
          </button>
          {onCloseMobile && (
            <button
              onClick={onCloseMobile}
              className="md:hidden p-1.5 text-fg-muted hover:text-fg hover:bg-panel rounded-md transition cursor-pointer"
              title="Chiudi la barra laterale"
            >
              <X size={18} />
            </button>
          )}
        </div>
      </div>

      {/* Selettore della vista principale */}
      {onViewChange && (
        <nav aria-label="Viste" className="p-2 border-b border-border bg-panel-header/30 grid grid-cols-3 gap-1 text-xs">
          {VIEWS.map(({ id, title, icon: Icon }) => (
            <a
              key={id}
              href={viewHref(id)}
              onClick={onPlainClick(() => onViewChange(id))}
              aria-current={currentView === id ? 'page' : undefined}
              className={`relative py-1.5 px-1 rounded-lg font-medium flex items-center justify-center gap-1 transition cursor-pointer ${
                currentView === id ? 'bg-accent text-accent-contrast shadow-xs' : 'text-fg-muted hover:text-fg hover:bg-panel'
              }`}
              title={title}
            >
              <Icon size={13} />
              <span className="truncate">{VIEW_LABELS[id]}</span>
              {(counts[id]?.value ?? 0) > 0 && (
                <span className={`absolute -top-1 right-0 px-1.5 rounded-full text-[11px] leading-4 tabular-nums ${STATUS_FILL.danger}`}>
                  {counts[id]!.value > 99 ? '99+' : counts[id]!.value}
                  <span className="sr-only"> {counts[id]!.what}</span>
                </span>
              )}
            </a>
          ))}
        </nav>
      )}

      {/* Clear All Confirmation Banner */}
      {showConfirmClearAll && (
        <div className="p-3 bg-rose-950/85 border-b border-rose-800 backdrop-blur-md flex flex-col gap-2">
          <div className="flex items-center gap-2 text-xs text-rose-200 font-medium">
            <AlertTriangle size={15} className="text-rose-400 shrink-0" />
            <span>Eliminare tutte le conversazioni e la loro cronologia?</span>
          </div>
          <div className="flex items-center justify-end gap-2 text-xs">
            <button
              onClick={() => setShowConfirmClearAll(false)}
              className="px-2.5 py-1 text-fg-muted hover:bg-panel rounded-sm transition cursor-pointer"
            >
              Annulla
            </button>
            <button
              onClick={handleConfirmClearAll}
              className={`px-2.5 py-1 ${STATUS_BUTTON.danger} font-medium rounded-sm transition shadow-xs cursor-pointer`}
            >
              Elimina tutte
            </button>
          </div>
        </div>
      )}

      {/* New Thread Action */}
      <div className="p-3">
        <button
          onClick={handleCreateNew}
          className="w-full py-2.5 px-3 bg-accent hover:bg-accent-hover text-accent-contrast rounded-xl font-medium text-xs flex items-center justify-center gap-2 shadow-lg shadow-accent/25 transition active:scale-[0.98] cursor-pointer"
        >
          <Plus size={16} />
          <span>Nuova conversazione</span>
        </button>
      </div>

      {/* Search Input */}
      <div className="px-3 pb-2">
        <div className="relative">
          <Search size={14} className="absolute left-2.5 top-2.5 text-fg-muted" />
          <input
            type="text"
            placeholder="Filtra conversazioni..."
            aria-label="Filtra conversazioni"
            value={searchTerm}
            onChange={(e) => setSearchTerm(e.target.value)}
            className="w-full bg-input-bg border border-input-border rounded-xl pl-8 pr-3 py-1.5 text-xs text-fg focus:border-accent transition"
          />
        </div>
      </div>

      {/* Thread List: ogni conversazione è un link alla sua URL; l'eliminazione è un pulsante a parte, non annidato */}
      <div className="flex-1 overflow-y-auto px-2 py-1 custom-scrollbar">
        {filteredThreads.length === 0 ? (
          <p className="p-4 text-center text-xs text-fg-muted">
            {searchTerm ? 'Nessuna conversazione trovata' : 'Ancora nessuna conversazione'}
          </p>
        ) : (
          <ul aria-label="Conversazioni" className="stack-y-1">
            {filteredThreads.map((thread) => {
              const isSelected = thread.thread_id === currentThreadId;
              const label = thread.title || thread.thread_id;
              return (
                <li key={thread.thread_id} className="relative group">
                  <a
                    href={formatRoute({ view: 'chat', threadId: thread.thread_id })}
                    onClick={onPlainClick(() => handleSelect(thread.thread_id))}
                    aria-current={isSelected ? 'true' : undefined}
                    className={`w-full text-left p-2.5 rounded-xl border transition-all flex flex-col gap-1 cursor-pointer ${
                      isSelected
                        ? 'bg-accent/15 border-accent/40 text-fg shadow-xs shadow-accent/15 ring-1 ring-accent/30'
                        : 'glass-card border-border/60 text-fg-muted hover:text-fg hover:border-border hover:bg-panel-header/50'
                    }`}
                  >
                    <span className="w-full flex items-center justify-between gap-2">
                      <span className="flex items-center gap-2 font-medium text-xs truncate">
                        {thread.is_active ? (
                          <span className="relative flex h-2 w-2 shrink-0 my-auto">
                            <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-accent opacity-75"></span>
                            <span className="relative inline-flex rounded-full h-2 w-2 bg-accent"></span>
                          </span>
                        ) : (
                          <MessageSquare size={14} className={isSelected ? 'text-accent-text' : 'text-fg-muted'} />
                        )}
                        <span className="truncate font-medium text-xs" title={thread.title ? `${thread.title} (${thread.thread_id})` : thread.thread_id}>
                          {label}
                        </span>
                      </span>
                      <span className="flex items-center gap-1 shrink-0">
                        {activeModes({ isolated: Boolean(thread.isolated), clean: Boolean(thread.clean), incognito: false }).map((mode) => {
                          const Icon = MODE_ICONS[mode];
                          const name = `Conversazione ${MODE_NAMES[mode].toLowerCase()}`;
                          return (
                            <span key={mode} role="img" aria-label={name} title={name} className="text-purple-400">
                              <Icon size={13} aria-hidden="true" />
                            </span>
                          );
                        })}
                        {thread.is_active && (
                          <span className="text-xs px-1.5 py-0.5 rounded-sm bg-accent/20 border border-accent/40 text-accent-text font-medium animate-tint-pulse">
                            In corso
                          </span>
                        )}
                        {thread.checkpoint_count > 0 && (
                          <span className="text-xs px-1.5 py-0.5 rounded-sm bg-panel border border-border/80 text-fg-muted tabular-nums">
                            {thread.checkpoint_count}
                          </span>
                        )}
                        {/* Posto del pulsante di eliminazione, che sta sopra il pulsante della conversazione */}
                        <span aria-hidden="true" className="w-5 shrink-0" />
                      </span>
                    </span>
                    {thread.last_message ? (
                      <span className="block w-full text-xs text-fg-muted truncate pl-5">
                        {thread.last_message}
                      </span>
                    ) : (
                      <span className="block w-full text-xs text-fg-muted italic truncate pl-5">
                        (Nessun messaggio / in attesa)
                      </span>
                    )}
                  </a>
                  <button
                    type="button"
                    onClick={() => onDeleteThread(thread.thread_id)}
                    className="absolute top-2.5 right-2.5 can-hover:opacity-0 group-hover:opacity-100 focus-visible:opacity-100 p-1 text-fg-muted hover:text-rose-400 hover:bg-panel rounded-sm transition cursor-pointer"
                    title="Elimina conversazione"
                    aria-label={`Elimina la conversazione ${label}`}
                  >
                    <Trash2 size={13} />
                  </button>
                </li>
              );
            })}
          </ul>
        )}
      </div>

      {/* Footer info */}
      <div className="p-3 border-t border-border text-xs text-fg-muted flex items-center justify-between">
        <span className="truncate">{appName}</span>
      </div>

      {/* Settings Modal */}
      {isSettingsOpen && (
        <LazyBoundary title="Errore nelle impostazioni" fallback={null}>
          <SettingsModal onClose={() => setIsSettingsOpen(false)} />
        </LazyBoundary>
      )}
    </aside>
  );
};
