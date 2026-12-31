import React, { useEffect, useState } from 'react';
import { BellRing, FileText, Inbox, Key, Layers, Plus, Sparkles, Workflow, Zap, type LucideIcon } from 'lucide-react';
import { getAutomationRunDetails, triggerAutomationRun, type AutomationRunDetails } from '../../api/automationRuns';
import { deleteAutomation, getAutomation, toggleAutomationEnabled, type AutomationSummary } from '../../api/automations';
import { POLL_INTERVAL_MS, useAutomationsData } from '../../hooks/useAutomationsData';
import { useConfirm } from '../../hooks/useConfirm';
import { useFeedback } from '../../hooks/useFeedback';
import { useRunActions } from '../../hooks/useRunActions';
import { useUserRequests } from '../../hooks/useUserRequests';
import { STATUS_FILL } from '../../theme/statusFill';
import { formatApiError } from '../../utils/error';
import { ConfirmDialog } from '../ConfirmDialog';
import { FeedbackToast } from '../FeedbackToast';
import { ApprovalsTab } from './ApprovalsTab';
import { ArtifactsView } from './artifacts/ArtifactsView';
import { AutomationCard, type AutomationActions } from './AutomationCard';
import { AutomationsHeader } from './AutomationsHeader';
import { EditAutomationModal } from './edit/EditAutomationModal';
import { IntegrationsTab } from './integrations/IntegrationsTab';
import { ParametersModal } from './ParametersModal';
import { RunInspectorModal } from './RunInspectorModal';
import { RunsTab } from './RunsTab';
import { TemplatesTab } from './TemplatesTab';
import { TriggerEditorModal } from './triggers/TriggerEditorModal';
import { UserRequests } from './UserRequests';
import { WatchesTab } from './watches/WatchesTab';

type Tab = 'automations' | 'watches' | 'artifacts' | 'runs' | 'approvals' | 'templates' | 'integrations';

interface AutomationsViewProps {
  /** Un artefatto da aprire subito nell'archivio (il link "Apri in Artefatti" della chat). */
  initialArtifactId?: string | null;
  /** Il link di un avviso: si apre la sua scheda. */
  openWatches?: boolean;
  /** Messaggi degli avvisi non ancora visti. */
  unreadWatches?: number;
  /** L'artefatto o la scheda del link è stato preso in carico: la URL torna a quella della vista. */
  onClearInitialRoute?: () => void;
  onOpenMobileSidebar?: () => void;
  /** "Apri la chat" di una richiesta di approvazione. */
  onOpenConversation?: (threadId: string) => void;
  /** Una richiesta di chat decisa dalla pagina. */
  onApprovalResolved?: React.ComponentProps<typeof ApprovalsTab>['onApprovalResolved'];
}

export const AutomationsView: React.FC<AutomationsViewProps> = ({
  initialArtifactId = null,
  openWatches = false,
  unreadWatches = 0,
  onClearInitialRoute,
  onOpenMobileSidebar,
  onOpenConversation,
  onApprovalResolved,
}) => {
  const { feedback, notify } = useFeedback();
  const data = useAutomationsData(notify);
  // Le richieste degli utenti stanno con le approvazioni e contano con loro
  const userRequests = useUserRequests(POLL_INTERVAL_MS);
  const waiting = data.approvals.length + userRequests.pending;
  const { confirm, dialog } = useConfirm();
  const runActions = useRunActions(notify, data.reload, data.setRuns, confirm);

  const [activeTab, setActiveTab] = useState<Tab>(initialArtifactId ? 'artifacts' : openWatches ? 'watches' : 'automations');
  const [artifactToOpen, setArtifactToOpen] = useState<string | null>(initialArtifactId);
  const [inspectedRun, setInspectedRun] = useState<AutomationRunDetails | null>(null);
  const [paramsTarget, setParamsTarget] = useState<{ automation: AutomationSummary; mode: 'edit' | 'run' } | null>(null);
  const [editTarget, setEditTarget] = useState<any | null>(null);
  const [triggersTarget, setTriggersTarget] = useState<AutomationSummary | null>(null);

  const inspectRun = async (runId: string) => {
    try {
      setInspectedRun(await getAutomationRunDetails(runId));
    } catch (err) {
      notify('error', `Impossibile caricare dettaglio run: ${formatApiError(err)}`);
    }
  };

  const openArtifacts = (artifactId: string | null) => {
    setArtifactToOpen(artifactId);
    setActiveTab('artifacts');
  };

  // Un link a un artefatto (anche con la vista già aperta): lo apre, e la URL torna quella della vista
  useEffect(() => {
    if (!initialArtifactId) return;
    setArtifactToOpen(initialArtifactId);
    setActiveTab('artifacts');
    onClearInitialRoute?.();
  }, [initialArtifactId, onClearInitialRoute]);

  useEffect(() => {
    if (!openWatches) return;
    setActiveTab('watches');
    onClearInitialRoute?.();
  }, [openWatches, onClearInitialRoute]);

  const automationActions: AutomationActions = {
    run: async (id, dryRun) => {
      try {
        const result = await triggerAutomationRun(id, dryRun, false);
        notify('success', `${dryRun ? 'Dry-Run (anteprima sicura)' : 'Esecuzione'} avviata per ${id} (ID: ${result.run_id})`);
        data.reload();
      } catch (err) {
        notify('error', `Errore avvio run: ${formatApiError(err)}`);
      }
    },
    remove: async (id) => {
      if (!(await confirm({ message: `Sei sicuro di voler eliminare l'automazione "${id}"?` }))) return;
      try {
        await deleteAutomation(id);
        notify('success', `Automazione "${id}" eliminata.`);
        data.reload();
      } catch (err) {
        notify('error', `Errore eliminazione: ${formatApiError(err)}`);
      }
    },
    toggleEnabled: async (auto) => {
      try {
        const res = await toggleAutomationEnabled(auto.id, !auto.enabled);
        data.setAutomations((prev) => prev.map((a) => (a.id === auto.id ? { ...a, enabled: res.enabled } : a)));
        notify('success', `Automazione '${auto.name}' ${res.enabled ? 'attivata' : 'disattivata'}.`);
      } catch (err) {
        notify('error', formatApiError(err, "Errore durante l'aggiornamento dello stato."));
      }
    },
    openParams: (automation, mode) => setParamsTarget({ automation, mode }),
    openTriggers: setTriggersTarget,
    openEditor: async (auto) => {
      try {
        setEditTarget(await getAutomation(auto.id));
      } catch (err) {
        notify('error', `Impossibile caricare l'automazione: ${formatApiError(err)}`);
      }
    },
    openReport: openArtifacts,
    inspectRun,
    copied: (message) => notify('success', message),
  };

  const tabs: Array<{ id: Tab; icon: LucideIcon; label: string; badge?: number }> = [
    { id: 'automations', icon: Layers, label: `Automazioni (${data.automations.length})` },
    { id: 'watches', icon: BellRing, label: 'Avvisi', badge: unreadWatches },
    { id: 'artifacts', icon: FileText, label: 'Artefatti & Report' },
    { id: 'runs', icon: Zap, label: `Storico Run (${data.runs.length})` },
    { id: 'approvals', icon: Inbox, label: 'Approvazioni in attesa', badge: waiting },
    { id: 'templates', icon: Sparkles, label: `Galleria template (${data.templates.length})` },
    { id: 'integrations', icon: Key, label: 'Integrazioni & Servizi' },
  ];

  return (
    <div className="flex-1 flex flex-col h-full bg-transparent text-fg overflow-hidden relative font-sans">
      <AutomationsHeader
        counts={{
          automations: data.automations.length,
          jobs: data.scheduledJobs.length,
          runs: data.runs.length,
          approvals: waiting,
        }}
        isLoading={data.isLoading}
        onRefresh={() => {
          data.reload();
          userRequests.reload();
        }}
        onOpenMobileSidebar={onOpenMobileSidebar}
      />

      <FeedbackToast feedback={feedback} />

      <div className="flex border-b border-border px-2 sm:px-4 bg-panel-header/20 shrink-0 overflow-x-auto">
        {tabs.map(({ id, icon: Icon, label, badge }) => (
          <button
            key={id}
            onClick={() => (id === 'artifacts' ? openArtifacts(null) : setActiveTab(id))}
            className={`py-2.5 sm:py-3 px-2.5 sm:px-4 text-xs font-medium border-b-2 transition flex items-center gap-1.5 sm:gap-2 cursor-pointer shrink-0 whitespace-nowrap ${
              activeTab === id ? 'border-accent text-accent-text' : 'border-transparent text-fg-muted hover:text-fg'
            }`}
          >
            <Icon size={15} /> {label}
            {Boolean(badge) && (
              <span className={`px-1.5 py-px rounded-full text-xs ${STATUS_FILL.danger} font-bold`}>{badge}</span>
            )}
          </button>
        ))}
      </div>

      {/* La scheda artefatti usa un layout a pannelli a tutta altezza, fuori dal contenitore scrollabile */}
      {activeTab === 'artifacts' ? (
        <ArtifactsView initialArtifactId={artifactToOpen} onFeedback={notify} />
      ) : (
        <div className="flex-1 overflow-y-auto p-3 sm:p-5">
          {activeTab === 'automations' && (
            <div className="stack-y-4">
              <div className="flex items-center justify-between pb-2">
                <h3 className="text-xs font-semibold text-fg-muted uppercase tracking-wider">Definizioni di Workflow Attive</h3>
                <button
                  onClick={() => setActiveTab('templates')}
                  className="px-3 py-1.5 bg-accent hover:bg-accent-hover text-accent-contrast rounded-xl text-xs font-medium flex items-center gap-1.5 shadow-xs transition cursor-pointer"
                >
                  <Plus size={14} /> Da Template
                </button>
              </div>

              {data.automations.length === 0 ? (
                <div className="text-center py-16 border border-dashed border-border rounded-2xl p-6 bg-panel/20">
                  <Workflow className="mx-auto text-fg-muted mb-3" size={36} />
                  <h4 className="text-sm font-semibold text-fg">Nessuna automazione attiva</h4>
                  <p className="text-xs text-fg-muted mt-1 max-w-sm mx-auto">
                    Configura la tua prima automazione partendo dalla galleria template (es. il riepilogo delle email del mattino).
                  </p>
                  <button
                    onClick={() => setActiveTab('templates')}
                    className="mt-4 px-4 py-2 bg-accent hover:bg-accent-hover text-accent-contrast rounded-xl text-xs font-medium transition"
                  >
                    Esplora la galleria dei template
                  </button>
                </div>
              ) : (
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                  {data.automations.map((auto) => (
                    <AutomationCard
                      key={auto.id}
                      automation={auto}
                      runs={data.runs.filter((r) => r.automation_id === auto.id)}
                      actions={automationActions}
                      runActions={runActions}
                    />
                  ))}
                </div>
              )}
            </div>
          )}

          {activeTab === 'watches' && <WatchesTab notify={notify} confirm={confirm} />}

          {activeTab === 'runs' && (
            <RunsTab runs={data.runs} runActions={runActions} onInspect={inspectRun} onOpenArtifacts={() => openArtifacts(null)} />
          )}

          {activeTab === 'approvals' && (
            <div className="stack-y-6">
              <UserRequests state={userRequests} notify={notify} />
              <ApprovalsTab
                approvals={data.approvals}
                notify={notify}
                reload={data.reload}
                othersWaiting={userRequests.pending > 0}
                onOpenConversation={onOpenConversation}
                onApprovalResolved={onApprovalResolved}
              />
            </div>
          )}

          {activeTab === 'templates' && (
            <TemplatesTab
              templates={data.templates}
              notify={notify}
              onInstalled={() => {
                setActiveTab('automations');
                data.reload();
              }}
            />
          )}

          {activeTab === 'integrations' && <IntegrationsTab onFeedback={notify} />}
        </div>
      )}

      <RunInspectorModal
        run={inspectedRun}
        isOpen={inspectedRun !== null}
        onClose={() => setInspectedRun(null)}
        onRefresh={() => inspectedRun && inspectRun(inspectedRun.run_id)}
      />

      <ParametersModal
        automation={paramsTarget?.automation ?? null}
        isOpen={paramsTarget !== null}
        mode={paramsTarget?.mode ?? 'edit'}
        onClose={() => setParamsTarget(null)}
        onSuccess={data.reload}
        onFeedback={notify}
      />

      {editTarget && (
        <EditAutomationModal
          automation={editTarget}
          onClose={() => setEditTarget(null)}
          onSuccess={data.reload}
          onFeedback={notify}
        />
      )}

      {triggersTarget && (
        <TriggerEditorModal
          automation={triggersTarget}
          onClose={() => setTriggersTarget(null)}
          onSaved={() => {
            data.reload();
            notify('success', `Trigger aggiornati per '${triggersTarget.name}'.`);
          }}
        />
      )}

      <ConfirmDialog {...dialog} />
    </div>
  );
};
