import React, { lazy, useState } from 'react';
import {
  Wrench,
  Activity,
  ShieldCheck,
  ChevronRight,
  Zap,
  X,
  Info,
  BookOpen,
  Globe,
  ExternalLink,
  MessageSquare,
  Cpu,
} from 'lucide-react';
import type { ApprovalAction, ResolveApprovalResponse } from './api/approvals';
import type {
  ExecutionTraceItem,
  PlanStructure,
  RollbackAction,
  WebPrefetchData,
  FormattedMessage,
} from './api/chat';
import { PlanViewer } from './components/PlanViewer';
import { ExecutionTraceViewer } from './components/ExecutionTraceViewer';
import { ApprovalsPanel } from './components/ApprovalsPanel';
import { LazyBoundary } from './components/LazyBoundary';

const KnowledgePanel = lazy(() =>
  import('./components/KnowledgePanel').then((m) => ({ default: m.KnowledgePanel })),
);

type PanelTab = 'diagnostics' | 'knowledge';

interface ToolLogProps {
  toolUsed?: string;
  planSteps?: string[];
  planStructure?: PlanStructure;
  executionTrace?: ExecutionTraceItem[];
  rollbackTrace?: RollbackAction[];
  mode?: string;
  webPrefetch?: WebPrefetchData;
  currentThreadId?: string | null;
  isOpen: boolean;
  onToggle: () => void;
  onCloseMobile?: () => void;
  messages?: FormattedMessage[];
  selectedMessageId?: string | null;
  onSelectMessageId?: (id: string | null) => void;
  /** Un'approvazione decisa dal pannello: la chat segna la scheda e, se il turno riprende, si aggancia. */
  onApprovalResolved?: (requestId: string, action: ApprovalAction, res: ResolveApprovalResponse) => void;
}

export const ToolLog: React.FC<ToolLogProps> = ({
  toolUsed,
  planSteps,
  planStructure,
  executionTrace,
  rollbackTrace,
  mode,
  webPrefetch,
  currentThreadId,
  isOpen,
  onToggle,
  onCloseMobile,
  messages,
  selectedMessageId,
  onSelectMessageId,
  onApprovalResolved,
}) => {
  const [tab, setTab] = useState<PanelTab>('diagnostics');

  // Filter assistant messages for selection
  const assistantMessages = (messages || []).filter((m) => m.sender === 'assistant');
  const selectedMsg = selectedMessageId
    ? assistantMessages.find((m) => m.id === selectedMessageId)
    : null;

  // Derive active values: if a specific message is selected, inspect that message; otherwise use live/props
  const latestAssistantMsg = (messages || []).slice().reverse().find((m) => m.sender === 'assistant');
  // Modalità, modello e metriche vengono dallo stesso messaggio (l'ultimo): durante il turno non si mescolano col turno prima
  const activeMode = selectedMsg ? selectedMsg.mode : latestAssistantMsg ? latestAssistantMsg.mode : mode;
  const activeTool = selectedMsg ? selectedMsg.tool_used : toolUsed;
  const activePlanSteps = selectedMsg ? selectedMsg.plan_steps : planSteps;
  const activePlanStructure = selectedMsg ? selectedMsg.plan_structure : planStructure;
  const activeExecutionTrace = selectedMsg ? selectedMsg.execution_trace : executionTrace;
  const activeRollbackTrace = selectedMsg ? selectedMsg.rollback_trace : rollbackTrace;
  const activeWebPrefetch = selectedMsg ? selectedMsg.web_prefetch : webPrefetch;
  const activeModel = selectedMsg ? selectedMsg.model : latestAssistantMsg?.model;
  const activeMetrics = selectedMsg ? selectedMsg.metrics : latestAssistantMsg?.metrics;

  const hasContent = Boolean(
    activeTool ||
    (activePlanSteps && activePlanSteps.length > 0) ||
    activePlanStructure ||
    (activeExecutionTrace && activeExecutionTrace.length > 0) ||
    (activeRollbackTrace && activeRollbackTrace.length > 0) ||
    (activeWebPrefetch && activeWebPrefetch.sources && activeWebPrefetch.sources.length > 0) ||
    activeMode ||
    activeModel ||
    activeMetrics
  );

  return (
    <aside
      aria-label="Diagnostica"
      className={`border-l border-border glass-panel flex flex-col transition-all duration-300 h-full w-[85vw] max-w-sm md:max-w-none shadow-2xl md:shadow-none ${
        isOpen ? 'md:w-80 lg:w-96' : 'md:w-12'
      }`}
      style={{
        backgroundColor: 'var(--panel)',
      }}
    >
      {/* Header / Toggle Button */}
      {/* Compresso (striscia da 48 px, da md in su) l'icona e la freccia stanno una sopra l'altra, alte quanto l'intestazione
          della chat; il nome resta per gli screen reader. La freccia indica dove va il pannello: a destra per comprimerlo,
          a sinistra per aprirlo. */}
      <div className={`p-3 border-b border-border flex items-center justify-between shrink-0 ${isOpen ? '' : 'md:p-0 md:h-14'}`}>
        <button
          type="button"
          onClick={onToggle}
          aria-expanded={isOpen}
          className={`flex items-center gap-2 text-fg-muted hover:text-fg transition w-full cursor-pointer min-w-0 ${
            isOpen ? '' : 'md:h-full md:flex-col md:justify-center md:gap-1'
          }`}
          title={isOpen ? 'Collassa pannello' : 'Espandi la diagnostica'}
        >
          <Activity size={18} className="text-accent-text shrink-0" aria-hidden="true" />
          <span className={isOpen ? 'font-semibold text-xs text-fg flex-1 text-left truncate' : 'sr-only'}>
            Diagnostica dell'agente
          </span>
          <ChevronRight
            size={16}
            aria-hidden="true"
            className={`text-fg-muted transition-transform shrink-0 hidden md:block ${isOpen ? '' : 'rotate-180'}`}
          />
        </button>

        {onCloseMobile && (
          <button
            onClick={onCloseMobile}
            className="md:hidden p-1.5 text-fg-muted hover:text-fg hover:bg-panel rounded-lg transition ml-1 cursor-pointer shrink-0"
            title="Chiudi diagnostica"
          >
            <X size={18} />
          </button>
        )}
      </div>

      {isOpen ? (
        <div className="flex-1 overflow-y-auto p-4 stack-y-4 custom-scrollbar">
          {/* Tab switcher: Diagnostics | Knowledge */}
          <div className="flex gap-1 bg-panel/80 rounded-xl p-1 border border-border">
            <button
              type="button"
              onClick={() => setTab('diagnostics')}
              aria-pressed={tab === 'diagnostics'}
              className={`flex-1 flex items-center justify-center gap-1.5 px-2 py-1.5 rounded-lg text-xs font-medium transition cursor-pointer ${
                tab === 'diagnostics'
                  ? 'bg-accent text-accent-contrast shadow-xs shadow-accent/25'
                  : 'text-fg-muted hover:text-fg'
              }`}
            >
              <Activity size={12} />
              Diagnostica
            </button>
            <button
              type="button"
              onClick={() => setTab('knowledge')}
              aria-pressed={tab === 'knowledge'}
              className={`flex-1 flex items-center justify-center gap-1.5 px-2 py-1.5 rounded-lg text-xs font-medium transition cursor-pointer ${
                tab === 'knowledge'
                  ? 'bg-accent text-accent-contrast shadow-xs shadow-accent/25'
                  : 'text-fg-muted hover:text-fg'
              }`}
            >
              <BookOpen size={12} />
              Knowledge
            </button>
          </div>

          {tab === 'knowledge' ? (
            /* Knowledge Base panel */
            <LazyBoundary title="Errore nel pannello Knowledge">
              <KnowledgePanel />
            </LazyBoundary>
          ) : (
            <>
              {/* Message Selector */}
              {assistantMessages.length > 0 && (
                <div className="flex flex-col gap-1.5 p-2.5 rounded-xl bg-panel/70 border border-border text-xs">
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5 text-fg-muted min-w-0">
                      <MessageSquare size={13} className="text-accent-text shrink-0" />
                      <span className="text-xs font-medium truncate">Messaggio:</span>
                    </div>
                    <select
                      value={selectedMessageId || 'latest'}
                      onChange={(e) =>
                        onSelectMessageId?.(e.target.value === 'latest' ? null : e.target.value)
                      }
                      aria-label="Messaggio da ispezionare"
                      className="bg-input-bg border border-input-border text-fg rounded-lg px-2 py-1 text-xs max-w-[170px] sm:max-w-[200px] truncate focus:border-accent"
                    >
                      <option value="latest">⚡ Ultimo / Live ({assistantMessages.length})</option>
                      {assistantMessages.map((m, idx) => {
                        let timeStr = '';
                        if (m.timestamp) {
                          if (m.timestamp.includes(':') && !m.timestamp.includes('T') && !m.timestamp.includes('-')) {
                            timeStr = m.timestamp;
                          } else {
                            const d = new Date(m.timestamp);
                            if (!isNaN(d.getTime())) {
                              timeStr = d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
                            }
                          }
                        }
                        return (
                          <option key={m.id} value={m.id}>
                            #{idx + 1} [{m.mode || 'agent'}] {timeStr}
                          </option>
                        );
                      })}
                    </select>
                  </div>

                  {selectedMessageId && (
                    <div className="flex items-center justify-between px-2 py-1 rounded-md bg-accent/10 border border-accent/20 text-accent-text text-xs">
                      <span className="truncate">
                        Ispezione msg #{assistantMessages.findIndex((m) => m.id === selectedMessageId) + 1}
                      </span>
                      <button
                        onClick={() => onSelectMessageId?.(null)}
                        className="underline text-xs hover:text-fg font-medium ml-2 cursor-pointer shrink-0"
                      >
                        Torna a Live
                      </button>
                    </div>
                  )}
                </div>
              )}

              {/* Pending Approvals */}
              <ApprovalsPanel threadId={currentThreadId} onResolved={onApprovalResolved} />

              {/* Active Mode Card */}
              {activeMode && (
                <div className="glass-card border border-border rounded-xl p-3.5 stack-y-1.5">
                  <div className="flex items-center gap-2 text-fg-muted text-xs">
                    <Zap size={14} className="text-amber-400" />
                    <span className="font-medium text-fg">Modalità dell'agente</span>
                  </div>
                  <div className="inline-flex items-center px-2.5 py-1 rounded-md text-xs font-mono font-bold bg-accent/15 text-accent-text border border-accent/30 uppercase tracking-wide">
                    {activeMode}
                  </div>
                </div>
              )}

              {/* LLM Model Card */}
              {activeModel && (
                <div className="glass-card border border-border rounded-xl p-3.5 stack-y-1.5">
                  <div className="flex items-center gap-2 text-fg-muted text-xs">
                    <Cpu size={14} className="text-accent-text" />
                    <span className="font-medium text-fg">Modello LLM</span>
                  </div>
                  <div className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md text-xs font-mono font-bold bg-panel text-fg border border-border">
                    <span className="truncate">{activeModel}</span>
                  </div>
                </div>
              )}

              {/* Performance & Token Metrics Card */}
              {activeMetrics && (
                <div className="glass-card border border-border rounded-xl p-3.5 stack-y-2">
                  <div className="flex items-center gap-2 text-fg-muted text-xs">
                    <Zap size={14} className="text-amber-400" />
                    <span className="font-medium text-fg">Metriche & Velocità</span>
                  </div>
                  <div className="grid grid-cols-2 gap-2 text-xs tabular-nums">
                    <div className="bg-panel border border-border/70 rounded-lg p-2">
                      <div className="text-xs text-fg-muted">Velocità LLM</div>
                      <div className="text-amber-400 font-bold text-sm mt-0.5">
                        {activeMetrics.tok_per_s ?? 0} <span className="text-xs font-normal text-fg-muted">tok/s</span>
                      </div>
                    </div>
                    <div className="bg-panel border border-border/70 rounded-lg p-2">
                      <div className="text-xs text-fg-muted">Token generati</div>
                      <div className="text-fg font-bold text-sm mt-0.5">
                        {activeMetrics.completion_tokens ?? 0} <span className="text-xs font-normal text-fg-muted">tok</span>
                      </div>
                    </div>
                    <div className="bg-panel border border-border/70 rounded-lg p-2">
                      <div className="text-xs text-fg-muted">Token del prompt</div>
                      <div className="text-fg font-medium mt-0.5">
                        {activeMetrics.prompt_tokens ?? 0}
                      </div>
                    </div>
                    <div className="bg-panel border border-border/70 rounded-lg p-2">
                      <div className="text-xs text-fg-muted">Durata del turno</div>
                      <div className="text-fg font-medium mt-0.5">
                        {activeMetrics.duration_s ?? 0}s
                      </div>
                    </div>
                  </div>
                </div>
              )}

              {/* Tool Used Card */}
              <div className="glass-card border border-border rounded-xl p-3.5 stack-y-2">
                <div className="flex items-center gap-2 text-fg-muted text-xs">
                  <Wrench size={14} className="text-emerald-400" />
                  <span className="font-medium text-fg">Tool eseguito</span>
                </div>
                {activeTool ? (
                  <div className="bg-emerald-500/10 border border-emerald-500/30 text-emerald-300 px-3 py-2 rounded-lg text-xs font-mono flex items-center justify-between shadow-xs">
                    <span className="truncate">{activeTool}</span>
                    <ShieldCheck size={16} className="text-emerald-400 shrink-0" />
                  </div>
                ) : activeMode === 'chat' || activeMode === 'ask' ? (
                  <div className="bg-panel border border-border text-fg-muted px-3 py-2 rounded-lg text-xs flex items-center gap-2">
                    <Info size={14} className="text-accent-text shrink-0" />
                    <span>Domanda informativa (nessun tool necessario)</span>
                  </div>
                ) : (
                  <p className="text-xs text-fg-muted italic">Nessun tool registrato per questa query.</p>
                )}
              </div>

              {/* Web Retrieval Context Card */}
              {activeWebPrefetch && (
                <div className="glass-card border border-border rounded-xl p-3.5 stack-y-2.5">
                  <div className="flex items-center justify-between text-xs">
                    <div className="flex items-center gap-2 text-fg-muted">
                      <Globe size={14} className="text-cyan-400" />
                      <span className="font-medium text-fg">Contesto web (prefetch)</span>
                    </div>
                    {activeWebPrefetch.provider_used && (
                      <span className="text-xs font-mono px-1.5 py-0.5 rounded-sm bg-cyan-950/60 border border-cyan-800/50 text-cyan-300">
                        {activeWebPrefetch.provider_used}
                        {activeWebPrefetch.latency_ms ? ` (${activeWebPrefetch.latency_ms}ms)` : ''}
                      </span>
                    )}
                  </div>

                  <div className="text-xs text-fg-muted bg-panel border border-border/70 rounded-lg p-2 stack-y-1">
                    <div className="text-xs text-fg-muted truncate">
                      Ricerca: <span className="text-fg">"{activeWebPrefetch.query}"</span>
                    </div>
                    {activeWebPrefetch.sources && activeWebPrefetch.sources.length > 0 ? (
                      <div className="stack-y-1.5 pt-1">
                        <div className="text-xs text-accent-text font-semibold uppercase tracking-wider">
                          {activeWebPrefetch.sources.length}{' '}
                          {activeWebPrefetch.sources.length === 1
                            ? 'Fonte Recuperata'
                            : 'Fonti Recuperate'}
                        </div>
                        <div className="stack-y-1 max-h-48 overflow-y-auto pr-1 custom-scrollbar">
                          {activeWebPrefetch.sources.map((src, sIdx) => (
                            <a
                              key={sIdx}
                              href={src.url}
                              target="_blank"
                              rel="noopener noreferrer"
                              className="block p-1.5 rounded-sm bg-panel-header border border-border/80 hover:border-accent transition group"
                            >
                              <div className="flex items-center justify-between gap-1">
                                <span className="text-xs font-medium text-fg group-hover:text-accent-text truncate">
                                  {src.title || src.url}
                                </span>
                                <ExternalLink
                                  size={10}
                                  className="text-fg-muted group-hover:text-accent-text shrink-0"
                                />
                              </div>
                              {src.snippet && (
                                <p className="text-xs text-fg-muted line-clamp-2 mt-0.5 leading-tight">
                                  {src.snippet}
                                </p>
                              )}
                            </a>
                          ))}
                        </div>
                      </div>
                    ) : (
                      <p className="text-xs text-fg-muted italic">
                        Nessun risultato web trovato per questa query.
                      </p>
                    )}
                  </div>
                </div>
              )}

              {/* Execution Trace & Reasoning Viewer */}
              <ExecutionTraceViewer
                reasoning={activeExecutionTrace?.find((t) => t.reasoning)?.reasoning}
                trace={activeExecutionTrace}
                rollbackTrace={activeRollbackTrace}
                compact={true}
                initialCollapsed={false}
              />

              {/* Plan Viewer */}
              <PlanViewer
                planSteps={activePlanSteps}
                planStructure={activePlanStructure}
                compact={true}
              />

              {!hasContent && (
                <div className="text-center py-8 text-xs text-fg-muted">
                  Invia un prompt per visualizzare i log dei tool e il piano di esecuzione.
                </div>
              )}
            </>
          )}
        </div>
      ) : (
        /* Collapsed Vertical Icons */
        <div className="flex-1 py-4 flex flex-col items-center gap-4">
          <button
            type="button"
            onClick={onToggle}
            className="p-2 rounded-lg text-fg-muted hover:text-fg transition cursor-pointer"
            title="Apri pannello diagnostica"
          >
            <Wrench size={16} />
          </button>
          {activeWebPrefetch && (
            <div className="p-2 text-cyan-400" title="Ricerca web preventiva attiva">
              <Globe size={16} />
            </div>
          )}
          {activeTool && (
            <div
              className="w-2 h-2 rounded-full bg-emerald-400 animate-ping"
              title="Attività tool rilevata"
            />
          )}
        </div>
      )}
    </aside>
  );
};
