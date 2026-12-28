// La scheda compatta di una richiesta in attesa: la domanda, un motivo, ciò che va sempre letto, Sì e No.
import React, { useState } from 'react';
import { AlertTriangle, ChevronDown, ChevronUp, ShieldAlert, X } from 'lucide-react';
import type { ApprovalAction } from '../../api/approvals';
import { approvalQuestion, shownPrefix, splitApprovalReasons, type ApprovalRequestInfo } from '../../utils/approvalCard';
import { clock } from '../../utils/clock';
import { alwaysAsks, isOnce, isThingApproval } from '../../utils/onceApproval';
import { STATUS_BUTTON } from '../../theme/statusFill';
import { ApprovalDetails } from './ApprovalDetails';
import { ApprovalPreview } from './ApprovalPreview';

interface PendingApprovalProps {
  request: ApprovalRequestInfo;
  /** Secondi rimasti a una richiesta `once:`; `null` per le altre. */
  secondsLeft: number | null;
  /** "Scade alle ...", nei dettagli. */
  deadline: string | null;
  /** Perché l'ultima pressione non è passata. */
  error: string | null;
  onDecide: (action: ApprovalAction) => void;
}

const button = 'inline-flex min-h-10 sm:min-h-8 items-center justify-center gap-1 rounded-lg px-2.5 sm:px-3 text-xs font-semibold transition cursor-pointer';
const quiet = `${button} border border-border text-fg-muted hover:text-fg hover:border-accent/40`;
const option = 'flex w-full min-h-10 sm:min-h-8 flex-col items-start justify-center rounded-lg border border-border bg-panel px-3 py-1 text-left text-xs font-semibold text-fg hover:border-accent transition cursor-pointer';

export const PendingApproval: React.FC<PendingApprovalProps> = ({ request, secondsLeft, deadline, error, onDecide }) => {
  const [showDetails, setShowDetails] = useState(false);
  const [showMore, setShowMore] = useState(false);
  const { requestId, toolName, argumentsData, commandPreview, commandPrefix, riskReason } = request;
  const { reasons, notices, dataExit } = splitApprovalReasons(riskReason);
  // Uscita di dati: si autorizza una volta o per questa chat, mai per sempre
  const isFlow = Boolean(commandPrefix?.startsWith('flow:'));
  const isNet = Boolean(commandPrefix?.startsWith('net:'));
  const isThing = isThingApproval(toolName, commandPrefix);
  // Scheda unica: il tool chiede conferma e la stessa chiamata farebbe uscire dati. Un "Sì" vale per entrambe
  const combined = !isFlow && dataExit !== null;
  // Una cosa protetta, e le azioni che chiedono ogni volta a una persona: solo sì o no
  const hasMore = !isOnce(commandPrefix) && !alwaysAsks(toolName);
  const prefix = isFlow || isThing || isNet
    ? null
    : shownPrefix(commandPrefix, commandPreview || argumentsData?.command || argumentsData?.cmd);
  const scope = prefix ? <span className="font-normal text-fg-muted [overflow-wrap:anywhere]">vale per «{prefix}»</span> : null;

  return (
    <div
      role="group"
      aria-label="Richiesta di conferma"
      tabIndex={-1}
      data-approval={requestId}
      className="rounded-xl border border-amber-500/40 bg-amber-950/20 p-3 stack-y-2 shadow-xs min-w-0"
    >
      <p className="flex items-start gap-2 text-sm font-semibold text-fg [overflow-wrap:anywhere]">
        <ShieldAlert size={16} className="shrink-0 mt-0.5 text-amber-400" aria-hidden="true" />
        <span data-testid={isThing ? 'thing-sentence' : 'approval-question'} className="min-w-0">
          {approvalQuestion(request)}
        </span>
      </p>

      {/* Un motivo, in una riga: gli altri e il testo intero stanno nei dettagli. Per una cosa della casa si legge tutto:
          dice chi la chiede */}
      {(isThing ? reasons : reasons.slice(0, 1)).map((reason) => (
        <p key={reason} data-testid="approval-reason" className={`text-xs text-fg-muted ${isThing ? '[overflow-wrap:anywhere]' : 'truncate'}`}>
          {reason}
        </p>
      ))}

      {notices.map((notice) => (
        <p key={notice} data-testid="approval-notice" className="flex items-start gap-2 text-xs text-amber-200 [overflow-wrap:anywhere]">
          <AlertTriangle size={14} className="shrink-0 mt-0.5 text-amber-400" aria-hidden="true" />
          <span className="min-w-0">{notice}</span>
        </p>
      ))}

      {combined && (
        <p data-testid="data-exit-reason" className="flex items-start gap-2 text-xs text-amber-200 [overflow-wrap:anywhere]">
          <AlertTriangle size={14} className="shrink-0 mt-0.5 text-amber-400" aria-hidden="true" />
          <span className="min-w-0">
            <strong>Uscita di dati:</strong> {dataExit} Il "Sì" vale anche per questa uscita; "sempre" la autorizza solo per questa
            chat.
          </span>
        </p>
      )}

      <ApprovalPreview request={request} />

      {secondsLeft !== null && secondsLeft > 0 && (
        <p role="timer" className="text-xs font-semibold text-amber-200">
          Scade tra {clock(secondsLeft)}
        </p>
      )}

      {error && (
        <p role="alert" className="flex items-center gap-2 rounded-lg border border-rose-500/40 bg-rose-500/10 p-2 text-xs text-rose-300">
          <X size={14} className="shrink-0" aria-hidden="true" />
          <span className="min-w-0 [overflow-wrap:anywhere]">{error}</span>
        </p>
      )}

      <div className="flex flex-wrap items-center gap-1.5 sm:gap-2">
        <button type="button" onClick={() => onDecide('approve')} className={`${button} min-w-12 sm:min-w-16 ${STATUS_BUTTON.success}`}>
          Sì
        </button>
        <button type="button" onClick={() => onDecide('deny')} className={`${button} min-w-12 sm:min-w-16 border border-rose-500/50 text-rose-300 hover:bg-rose-500/10`}>
          No
        </button>
        {hasMore && (
          <button type="button" aria-expanded={showMore} onClick={() => setShowMore((v) => !v)} className={quiet}>
            Altro {showMore ? <ChevronUp size={13} aria-hidden="true" /> : <ChevronDown size={13} aria-hidden="true" />}
          </button>
        )}
        <button type="button" aria-expanded={showDetails} onClick={() => setShowDetails((v) => !v)} className={`${quiet} ml-auto`}>
          Dettagli {showDetails ? <ChevronUp size={13} aria-hidden="true" /> : <ChevronDown size={13} aria-hidden="true" />}
        </button>
      </div>

      {hasMore && showMore && (
        <div className="stack-y-1.5" onKeyDown={(e) => e.key === 'Escape' && setShowMore(false)}>
          <button type="button" onClick={() => onDecide('approve_thread')} className={option} title="Consenti per tutti i turni di questa conversazione senza chiedere altre conferme">
            <span>Sì, per questa chat</span>
            {scope}
          </button>
          {!isFlow && (
            <button
              type="button"
              onClick={() => onDecide('approve_always')}
              className={option}
              title={isNet ? "Aggiungi l'host alla lista degli host ammessi" : 'Salva autorizzazione persistente: non verrà mai più richiesta per questo comando'}
            >
              <span>Sì, sempre</span>
              {isNet ? <span className="font-normal text-fg-muted [overflow-wrap:anywhere]">aggiunge {commandPrefix!.slice(4).trim()} agli host ammessi</span> : scope}
            </button>
          )}
        </div>
      )}

      {showDetails && <ApprovalDetails request={request} deadline={deadline} />}
    </div>
  );
};
