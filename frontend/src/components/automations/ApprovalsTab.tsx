import React from 'react';
import { Check, CheckCircle, Shield, Trash2, X } from 'lucide-react';
import {
  clearExpiredAutomationApprovals,
  deleteAutomationApproval,
  resolveAutomationApproval,
  type AutomationApprovalItem,
} from '../../api/automationRuns';
import { useConfirm } from '../../hooks/useConfirm';
import { useOnceCountdown } from '../../hooks/useOnceCountdown';
import { clock } from '../../utils/clock';
import { isThingApproval } from '../../utils/onceApproval';
import type { Notify } from '../../hooks/useFeedback';
import { formatApiError } from '../../utils/error';
import { STATUS_BUTTON } from '../../theme/statusFill';
import { ConfirmDialog } from '../ConfirmDialog';
import { AutoReviewNote } from '../security/AutoReviewNote';

interface ApprovalsTabProps {
  approvals: AutomationApprovalItem[];
  notify: Notify;
  reload: () => void;
}

interface ApprovalEntryProps {
  apr: AutomationApprovalItem;
  onResolve: (action: 'approve' | 'deny') => void;
  onRemove: () => void;
}

const ApprovalEntry: React.FC<ApprovalEntryProps> = ({ apr, onResolve, onRemove }) => {
  const isWorkflow = Boolean(apr.step_run_id);
  const isThing = isThingApproval(apr.tool_name, apr.command_prefix);
  const { secondsLeft } = useOnceCountdown({
    requestId: apr.request_id,
    commandPrefix: apr.command_prefix,
    createdAt: apr.created_at,
    expiresAt: apr.expires_at,
    askServer: true,
  });
  const expired = secondsLeft === 0;

  return (
    <div className="p-4 rounded-xl bg-panel border border-amber-500/40 shadow-md stack-y-3">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="flex items-center gap-2 min-w-0">
          <span className="p-1.5 rounded-lg bg-amber-500/20 text-amber-300">
            <Shield size={16} />
          </span>
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h4 className="text-xs font-bold text-fg">{isThing ? 'Azione da confermare' : `Azione Richiesta: ${apr.tool_name}`}</h4>
              <span
                className={`px-2 py-0.5 rounded-sm text-xs font-semibold border ${
                  isWorkflow ? 'bg-accent/15 text-accent-text border-accent/30' : 'bg-sky-500/15 text-sky-300 border-sky-500/30'
                }`}
              >
                {isWorkflow ? 'Workflow' : 'Conversazione'}
              </span>
            </div>
            <span className="text-xs font-mono text-fg-muted [overflow-wrap:anywhere]">
              {isWorkflow ? 'Run' : 'Conversazione'}: {apr.run_id} • Richiesta: {apr.request_id}
            </span>
            {secondsLeft !== null && (
              <div role={expired ? 'status' : 'timer'} className="text-xs font-semibold text-amber-200">
                {expired ? 'Scaduta: non si può più decidere.' : `Scade tra ${clock(secondsLeft)}`}
              </div>
            )}
          </div>
        </div>

        <div className="flex items-center gap-2">
          {!expired && (
            <>
              <button
                onClick={() => onResolve('approve')}
                className={`px-3 py-1.5 ${STATUS_BUTTON.success} rounded-lg text-xs font-medium flex items-center gap-1 shadow-xs transition`}
              >
                <Check size={14} /> Approva ed Esegui
              </button>
              <button
                onClick={() => onResolve('deny')}
                className={`px-3 py-1.5 ${STATUS_BUTTON.danger} rounded-lg text-xs font-medium flex items-center gap-1 transition`}
              >
                <X size={14} /> Nega
              </button>
            </>
          )}
          <button
            onClick={onRemove}
            className="p-1.5 text-fg-muted hover:text-rose-400 hover:bg-rose-950/30 rounded-lg transition"
            title="Elimina richiesta"
          >
            <Trash2 size={15} />
          </button>
        </div>
      </div>

      <div className="p-3 rounded-lg bg-bg/60 border border-border/60 text-xs stack-y-1.5">
        {isThing && apr.command_preview && <p className="text-sm font-semibold text-fg [overflow-wrap:anywhere]">{apr.command_preview}</p>}
        <div className="text-fg-muted [overflow-wrap:anywhere]">
          <span className="font-semibold text-fg">Motivo Guardrail:</span> {apr.risk_reason || 'Conferma richiesta da policy.'}
        </div>
        <AutoReviewNote review={apr.auto_review} compact />
        {!isThing && apr.command_preview && <div className="font-mono text-xs text-amber-300">anteprima: {apr.command_preview}</div>}
        {apr.arguments &&
          (isThing ? (
            <details>
              <summary className="min-h-10 flex items-center text-fg-muted cursor-pointer">Dettagli</summary>
              <pre className="text-xs text-fg-muted overflow-x-auto max-h-32">{JSON.stringify(apr.arguments, null, 2)}</pre>
            </details>
          ) : (
            <pre className="text-xs text-fg-muted overflow-x-auto max-h-32 mt-1">
              {JSON.stringify(apr.arguments, null, 2)}
            </pre>
          ))}
      </div>
    </div>
  );
};

export const ApprovalsTab: React.FC<ApprovalsTabProps> = ({ approvals, notify, reload }) => {
  const { confirm, dialog } = useConfirm();
  const attempt = async (action: () => Promise<string>, failure: string) => {
    try {
      notify('success', await action());
      reload();
    } catch (err) {
      notify('error', `${failure}: ${formatApiError(err)}`);
    }
  };

  const resolve = (apr: AutomationApprovalItem, action: 'approve' | 'deny') =>
    attempt(async () => {
      await resolveAutomationApproval(apr.run_id, apr.request_id, action);
      return `Richiesta ${action === 'approve' ? 'approvata ed eseguita' : 'negata'} con successo.`;
    }, 'Errore risoluzione');

  const remove = async (requestId: string) => {
    if (!(await confirm({ message: 'Sei sicuro di voler eliminare questa richiesta di approvazione?' }))) return;
    attempt(async () => {
      await deleteAutomationApproval(requestId);
      return 'Richiesta di approvazione eliminata.';
    }, 'Errore eliminazione');
  };

  const clearExpired = () =>
    attempt(async () => {
      const res = await clearExpiredAutomationApprovals();
      return `Rimosse ${res.cleared_count} approvazioni scadute.`;
    }, 'Errore pulizia scadute');

  return (
    <div className="stack-y-4">
      <ConfirmDialog {...dialog} />
      <div className="flex items-center justify-between">
        <h3 className="text-xs font-semibold text-fg-muted uppercase tracking-wider">Richieste di Approvazione in Sospeso</h3>
        <button
          onClick={clearExpired}
          className="px-2.5 py-1 text-xs text-fg-muted hover:text-fg bg-panel border border-border hover:border-accent/40 rounded-lg flex items-center gap-1.5 transition"
          title="Rimuovi le richieste di approvazione scadute"
        >
          <Trash2 size={13} />
          <span>Pulisci Scadute</span>
        </button>
      </div>

      {approvals.length === 0 ? (
        <div className="text-center py-16 border border-dashed border-border rounded-xl p-6 bg-panel/20">
          <CheckCircle className="mx-auto text-emerald-400 mb-2" size={32} />
          <h4 className="text-sm font-semibold text-fg">Nessuna approvazione pendente</h4>
          <p className="text-xs text-fg-muted mt-1">
            Tutti i workflow e le sessioni stanno procedendo normalmente entro i limiti autorizzati.
          </p>
        </div>
      ) : (
        <div className="stack-y-3">
          {approvals.map((apr) => (
            <ApprovalEntry key={apr.request_id} apr={apr} onResolve={(action) => resolve(apr, action)} onRemove={() => remove(apr.request_id)} />
          ))}
        </div>
      )}
    </div>
  );
};
