// Una richiesta decisa: una riga sottile e grigia, che si apre sui dettagli.
import React, { useState } from 'react';
import { ChevronDown, ChevronRight, Loader2, ShieldAlert, ShieldCheck } from 'lucide-react';
import type { ApprovalAction } from '../../api/approvals';
import { approvalQuestion, DECISION_LABELS, decisionText, type ApprovalOutcome, type ApprovalRequestInfo } from '../../utils/approvalCard';
import { ApprovalDetails } from './ApprovalDetails';
import { ApprovalPreview } from './ApprovalPreview';

interface DecidedApprovalProps {
  request: ApprovalRequestInfo;
  outcome: ApprovalOutcome;
  action?: ApprovalAction;
  /** La decisione è appena partita e il server non ha ancora risposto. */
  sending?: boolean;
  /** Perché si è chiusa mentre era a schermo (già decisa altrove, scaduta). */
  note?: string | null;
}

export const DecidedApproval: React.FC<DecidedApprovalProps> = ({ request, outcome, action, sending = false, note }) => {
  const [open, setOpen] = useState(false);
  const Icon = outcome === 'approved' ? ShieldCheck : ShieldAlert;
  const Chevron = open ? ChevronDown : ChevronRight;

  return (
    <div data-approval={request.requestId} data-testid="approval-decided" className="min-w-0 stack-y-1">
      <button
        type="button"
        aria-expanded={open}
        aria-busy={sending}
        onClick={() => setOpen((v) => !v)}
        className="flex w-full min-h-10 sm:min-h-6 items-center gap-1.5 text-left text-xs text-fg-muted hover:text-fg cursor-pointer"
      >
        <Icon size={13} className="shrink-0" aria-hidden="true" />
        <span className="min-w-0 [overflow-wrap:anywhere]">
          {DECISION_LABELS[outcome]}: {approvalQuestion(request).replace(/\s*\?$/, '')}
        </span>
        {sending ? <Loader2 size={12} className="shrink-0 animate-spin" aria-hidden="true" /> : <Chevron size={12} className="shrink-0" aria-hidden="true" />}
      </button>
      {note && (
        <p role="status" className="text-xs text-amber-200 [overflow-wrap:anywhere]">
          {note}
        </p>
      )}
      {open && (
        <div className="rounded-lg border border-border bg-panel/60 p-2.5 stack-y-2">
          {action && !sending && <p className="text-xs text-fg">{decisionText(request, action)}</p>}
          <ApprovalPreview request={request} />
          <ApprovalDetails request={request} />
        </div>
      )}
    </div>
  );
};
