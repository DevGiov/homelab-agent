import React, { useState } from 'react';
import { Check, CheckCircle, MessageSquare, Shield, Trash2, X } from 'lucide-react';
import {
  clearExpiredAutomationApprovals,
  deleteAutomationApproval,
  resolveAutomationApproval,
  type AutomationApprovalItem,
} from '../../api/automationRuns';
import type { ApprovalAction, ResolveApprovalResponse } from '../../api/approvals';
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
  /** Sopra c'è altro in attesa: un elenco vuoto non dice che non c'è niente. */
  othersWaiting?: boolean;
  /** Apre la conversazione di una richiesta nata in chat. */
  onOpenConversation?: (threadId: string) => void;
  /** La richiesta di una chat è stata decisa da qui: la conversazione aperta riprende. */
  onApprovalResolved?: (requestId: string, action: ApprovalAction, res: ResolveApprovalResponse) => void;
}

/** La conversazione di una richiesta che non è di una run (`run_id` è l'id del thread). */
const chatThreadOf = (apr: AutomationApprovalItem): string | null =>
  apr.step_run_id || apr.run_id === 'chat_session' ? null : apr.run_id;

interface ApprovalEntryProps {
  apr: AutomationApprovalItem;
  /** La decisione è partita: non se ne manda un'altra. */
  busy: boolean;
  onResolve: (action: 'approve' | 'deny') => void;
  onRemove: () => void;
  onOpenConversation?: (threadId: string) => void;
}

const ApprovalEntry: React.FC<ApprovalEntryProps> = ({ apr, busy, onResolve, onRemove, onOpenConversation }) => {
  const threadId = chatThreadOf(apr);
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
              <h4 className="text-xs font-bold text-fg [overflow-wrap:anywhere]">
                {apr.question && !isThing ? apr.question : isThing ? 'Azione da confermare' : `Azione Richiesta: ${apr.tool_name}`}
              </h4>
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

        <div className="flex flex-wrap items-center gap-2">
          {threadId && onOpenConversation && (
            <button
              type="button"
              onClick={() => onOpenConversation(threadId)}
              className="px-3 py-1.5 min-h-10 md:min-h-0 rounded-lg border border-border text-xs font-medium text-accent-text flex items-center gap-1 hover:border-accent transition cursor-pointer"
            >
              <MessageSquare size={14} aria-hidden="true" /> Apri la chat
            </button>
          )}
          {!expired && (
            <>
              <button
                onClick={() => onResolve('approve')}
                disabled={busy}
                className={`px-3 py-1.5 min-h-10 md:min-h-0 ${STATUS_BUTTON.success} rounded-lg text-xs font-medium flex items-center gap-1 shadow-xs transition disabled:opacity-50 cursor-pointer`}
              >
                <Check size={14} /> Approva ed Esegui
              </button>
              <button
                onClick={() => onResolve('deny')}
                disabled={busy}
                className={`px-3 py-1.5 min-h-10 md:min-h-0 ${STATUS_BUTTON.danger} rounded-lg text-xs font-medium flex items-center gap-1 transition disabled:opacity-50 cursor-pointer`}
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

export const ApprovalsTab: React.FC<ApprovalsTabProps> = ({
  approvals,
  notify,
  reload,
  othersWaiting = false,
  onOpenConversation,
  onApprovalResolved,
}) => {
  const { confirm, dialog } = useConfirm();
  const [busy, setBusy] = useState<ReadonlySet<string>>(new Set());
  const attempt = async (action: () => Promise<string>, failure: string) => {
    try {
      notify('success', await action());
    } catch (err) {
      notify('error', `${failure}: ${formatApiError(err)}`);
    }
    // Anche dopo un errore: la richiesta può essere già stata decisa o scaduta, e l'elenco lo deve dire
    reload();
  };

  const resolve = async (apr: AutomationApprovalItem, action: 'approve' | 'deny') => {
    setBusy((ids) => new Set(ids).add(apr.request_id));
    await attempt(async () => {
      const res = await resolveAutomationApproval(apr.run_id, apr.request_id, action);
      // Di una chat risponde come la strada della chat: il turno riprende, e la risposta arriva nella conversazione
      if (chatThreadOf(apr)) {
        onApprovalResolved?.(apr.request_id, action, res);
        return `Richiesta ${action === 'approve' ? 'approvata' : 'negata'}${res.resumed ? ': il seguito arriva nella chat' : ''}.`;
      }
      return `Richiesta ${action === 'approve' ? 'approvata ed eseguita' : 'negata'} con successo.`;
    }, 'Errore risoluzione');
    setBusy((ids) => new Set([...ids].filter((id) => id !== apr.request_id)));
  };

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
        othersWaiting ? (
          <p className="text-xs text-fg-muted">Nessun'altra approvazione in attesa.</p>
        ) : (
          <div className="text-center py-16 border border-dashed border-border rounded-xl p-6 bg-panel/20">
            <CheckCircle className="mx-auto text-emerald-400 mb-2" size={32} />
            <h4 className="text-sm font-semibold text-fg">Nessuna approvazione pendente</h4>
            <p className="text-xs text-fg-muted mt-1">
              Tutti i workflow e le sessioni stanno procedendo normalmente entro i limiti autorizzati.
            </p>
          </div>
        )
      ) : (
        <div className="stack-y-3">
          {approvals.map((apr) => (
            <ApprovalEntry
              key={apr.request_id}
              apr={apr}
              busy={busy.has(apr.request_id)}
              onResolve={(action) => resolve(apr, action)}
              onRemove={() => remove(apr.request_id)}
              onOpenConversation={onOpenConversation}
            />
          ))}
        </div>
      )}
    </div>
  );
};
