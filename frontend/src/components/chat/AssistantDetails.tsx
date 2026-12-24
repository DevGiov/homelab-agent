import React from 'react';
import { Globe, AlertTriangle, Lock } from 'lucide-react';
import type { ResolveApprovalResponse } from '../../api/approvals';
import type { FormattedMessage } from '../../api/chat';
import { fallbackNotice } from '../../utils/chatMessages';
import { ExecutionTraceViewer } from '../ExecutionTraceViewer';
import { InlineApprovalCard } from '../InlineApprovalCard';
import { PlanViewer } from '../PlanViewer';

interface AssistantDetailsProps {
  message: FormattedMessage;
  threadId: string | null;
  isLoading: boolean;
  onExecutePlan: (summary: string) => void;
  /** Presente se la risposta si può rigenerare con il provider di ripiego. */
  onAnswerLocally?: () => void;
  /** Rifà la risposta con il provider da cui il turno ha ripiegato, dopo una conferma. */
  onRedo?: () => void;
  onApprovalResolved?: (requestId: string, action: string, res?: ResolveApprovalResponse) => void;
}

/** Richiesta di approvazione del messaggio: dai campi del messaggio o dal passo della trace che la richiede. */
function pendingApproval(msg: FormattedMessage) {
  const step = msg.execution_trace?.find((t) => t.approval_required);
  if (!msg.approval_required && !step) return null;
  const requestId = msg.request_id || step?.request_id;
  if (!requestId) return null;
  return {
    requestId,
    toolName: msg.tool_used || step?.tool_name || 'tool',
    argumentsData: step?.args,
    commandPreview: msg.command_preview || step?.command_preview,
    commandPrefix: msg.command_prefix || step?.command_prefix,
    riskReason: msg.risk_reason || step?.risk_reason || msg.approval_prompt,
    autoReview: msg.auto_review || step?.auto_review,
    expiresAt: msg.expires_at || step?.expires_at,
  };
}

/** Avviso dei ricordi pertinenti che il provider del turno non poteva ricevere (SENSITIVITY_DESIGN 9.7). */
function withheldNotice(relevant: number): string {
  return relevant === 1
    ? 'Un ricordo pertinente è rimasto fuori: il provider di questo turno non può riceverlo.'
    : `${relevant} ricordi pertinenti sono rimasti fuori: il provider di questo turno non può riceverli.`;
}

function domainOf(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./, '');
  } catch {
    return url;
  }
}

/** Viste inline sotto la risposta: piano, approvazione, trace di esecuzione, avvisi di ripiego al modello locale e fonti web. */
export const AssistantDetails: React.FC<AssistantDetailsProps> = ({
  message: msg,
  threadId,
  isLoading,
  onExecutePlan,
  onApprovalResolved,
  onAnswerLocally,
  onRedo,
}) => {
  const approval = pendingApproval(msg);
  const sources = msg.web_prefetch?.sources ?? [];
  const fallbacks = msg.fallbacks ?? [];
  const withheld = msg.memory_withheld;
  const hasTrace = Boolean(msg.reasoning || msg.execution_trace?.length || msg.rollback_trace?.length);

  return (
    <>
      {(msg.mode?.toLowerCase() === 'plan' || Boolean(msg.plan_steps?.length || msg.plan_structure?.nodes?.length)) && (
        <PlanViewer
          planSteps={msg.plan_steps}
          planStructure={msg.plan_structure}
          // I `nodes` con il loro stato ci sono solo per un piano in esecuzione o eseguito: non si fa ripartire
          onExecutePlan={msg.plan_structure?.nodes ? undefined : onExecutePlan}
          isLoading={isLoading}
        />
      )}

      {approval && (
        <InlineApprovalCard
          {...approval}
          threadId={threadId}
          isResolvedInitially={msg.approval_resolved}
          resolvedActionInitially={msg.approval_action}
          // Il messaggio non si muta: chi ha lo stato (useChat) segna la scheda decisa
          onResolved={(action, res) => onApprovalResolved?.(approval.requestId, action, res)}
        />
      )}

      {hasTrace && (
        <ExecutionTraceViewer
          reasoning={msg.reasoning}
          trace={msg.execution_trace}
          rollbackTrace={msg.rollback_trace}
          initialCollapsed={true}
        />
      )}

      {fallbacks.length > 0 && (
        <ul className="mt-3 stack-y-1.5" aria-label="Avvisi sul modello usato">
          {fallbacks.map((f) => (
            <li
              key={`${f.from}>${f.to}:${f.reason}`}
              className="flex items-start gap-1.5 rounded-lg border border-amber-500/30 bg-amber-500/10 px-2 py-1 text-xs text-amber-300"
            >
              <AlertTriangle size={12} className="mt-0.5 shrink-0" aria-hidden="true" />
              <span>{fallbackNotice(f)}</span>
            </li>
          ))}
        </ul>
      )}
      {fallbacks.length > 0 && onRedo && (
        <button
          type="button"
          onClick={onRedo}
          disabled={isLoading}
          className="mt-1.5 max-w-full rounded-md border border-border px-2 py-0.5 text-xs text-fg [overflow-wrap:anywhere] hover:border-accent hover:text-accent-text transition cursor-pointer disabled:opacity-50 disabled:cursor-default"
        >
          Rifai con {fallbacks[0].from}
        </button>
      )}

      {withheld && withheld.relevant > 0 && (
        <div
          className="mt-3 flex flex-wrap items-center gap-x-2 gap-y-1 rounded-lg border border-border/80 bg-panel/60 px-2 py-1.5 text-xs text-fg-muted"
          data-testid="memory-withheld"
        >
          <Lock size={12} className="shrink-0" aria-hidden="true" />
          <span>{withheldNotice(withheld.relevant)}</span>
          {onAnswerLocally && (
            <button
              type="button"
              onClick={onAnswerLocally}
              disabled={isLoading}
              className="ml-auto rounded-md border border-border px-2 py-0.5 text-fg hover:border-accent hover:text-accent-text transition cursor-pointer disabled:opacity-50 disabled:cursor-default"
            >
              Rispondi in locale
            </button>
          )}
        </div>
      )}

      {sources.length > 0 && (
        <div className="mt-3 pt-2.5 border-t border-border/60">
          <div className="flex items-center gap-1.5 text-xs font-medium text-accent-text mb-1.5">
            <Globe size={12} className="text-accent-text" />
            <span>Fonti web consultate:</span>
          </div>
          <div className="flex flex-wrap gap-1.5">
            {sources.slice(0, 5).map((src, idx) => (
              <a
                key={idx}
                href={src.url}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-panel/80 hover:bg-panel border border-border/80 hover:border-accent text-fg-muted hover:text-fg text-xs transition group"
                title={`${src.title}\n${src.url}`}
              >
                <span className="truncate max-w-[140px]">{domainOf(src.url)}</span>
              </a>
            ))}
          </div>
        </div>
      )}
    </>
  );
};
