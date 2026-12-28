// La richiesta di approvazione di un messaggio: la scheda compatta finché aspetta, una riga sottile quando è decisa.
import React, { useEffect, useRef, useState } from 'react';
import { resolveApproval, type ApprovalAction, type ResolveApprovalResponse } from '../api/approvals';
import { useApprovalWatch } from '../hooks/useApprovalWatch';
import { useOnceCountdown } from '../hooks/useOnceCountdown';
import {
  closedFromError,
  closedMessage,
  formatApprovalDeadline,
  outcomeOfAction,
  outcomeOfClosed,
  type ApprovalDecision,
  type ApprovalRequestInfo,
  type ClosedApproval,
} from '../utils/approvalCard';
import { formatApiError } from '../utils/error';
import { isOnce } from '../utils/onceApproval';
import { DecidedApproval } from './approval/DecidedApproval';
import { PendingApproval } from './approval/PendingApproval';

export interface InlineApprovalCardProps extends ApprovalRequestInfo {
  /** Com'è andata, se il messaggio lo sa (cronologia, pannello laterale); assente o `null` finché aspetta. */
  decision?: ApprovalDecision | null;
  onResolved?: (action: ApprovalAction, result: ResolveApprovalResponse) => void;
  /** La richiesta risulta decisa o chiusa altrove: la conversazione va riletta. */
  onStale?: () => void;
  /** Con un turno in corso la conversazione non si rilegge: non si chiede al server. */
  busy?: boolean;
  /** L'avatar accanto alla scheda; una richiesta decisa non ne ha, e la riga si allinea al testo. */
  avatar?: React.ReactNode;
  /** Ciò che sta sotto la scheda finché aspetta. */
  children?: React.ReactNode;
}

export const InlineApprovalCard: React.FC<InlineApprovalCardProps> = ({
  decision = null,
  onResolved,
  onStale,
  busy = false,
  avatar,
  children,
  ...request
}) => {
  const { requestId, commandPrefix, expiresAt } = request;
  // La scelta partita da qui: mentre va (`sending`) la riga c'è già; se non passa si torna alla scheda
  const [sent, setSent] = useState<{ action: ApprovalAction; sending: boolean } | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  // Chiusa dal backend (404 / 409 già risolta / 410)
  const [closedByServer, setClosedByServer] = useState<ClosedApproval | null>(null);
  const [now, setNow] = useState<Date>(() => new Date());
  const decided = Boolean(decision || sent || closedByServer);
  const once = isOnce(commandPrefix);
  const { secondsLeft, gone } = useOnceCountdown({ requestId, commandPrefix, expiresAt, askServer: true, done: decided });
  // Per una richiesta `once:` l'orologio del browser non conta: conta il tempo passato da quando è arrivata
  const deadlineMs = expiresAt && !once ? new Date(expiresAt).getTime() : NaN;
  const deadline = expiresAt && !once ? formatApprovalDeadline(expiresAt, now) : null;
  const closed: ClosedApproval | null =
    closedByServer ?? (!decision && !sent && (deadline?.expired || secondsLeft === 0) ? { code: 'expired', expiresAt } : null);

  // La conversazione si rilegge una volta sola per richiesta
  const told = useRef(false);
  const stale = () => {
    if (told.current) return;
    told.current = true;
    onStale?.();
  };
  useApprovalWatch(requestId, Boolean(onStale) && !once && !busy && !decided && !closed, stale);
  useEffect(() => {
    if (gone) stale();
  }, [gone]); // eslint-disable-line react-hooks/exhaustive-deps

  // La scheda passa a "scaduta" quando arriva la scadenza mentre è a schermo
  useEffect(() => {
    if (decided || !Number.isFinite(deadlineMs)) return;
    const delay = deadlineMs - Date.now();
    if (delay < 0) return;
    const timer = setTimeout(() => setNow(new Date()), Math.min(delay + 1, 2_147_483_647));
    return () => clearTimeout(timer);
  }, [deadlineMs, decided, now]);

  const decide = async (action: ApprovalAction) => {
    setErrorMsg(null);
    setSent({ action, sending: true });
    try {
      const res = await resolveApproval(requestId, action);
      setSent({ action, sending: false });
      onResolved?.(action, res);
    } catch (err) {
      setSent(null);
      const answer = closedFromError(err);
      if (answer) {
        setClosedByServer(answer);
        setNow(new Date());
        stale();
        return;
      }
      setErrorMsg(formatApiError(err, 'Errore durante la risoluzione'));
    }
  };

  const closedText = (): string | null => {
    if (!closed) return null;
    if (!once) return closedMessage(closed, now, expiresAt);
    if (closedByServer) return closedByServer.message ?? closedMessage(closedByServer, now);
    return gone
      ? 'Questa richiesta non è più in attesa: è scaduta o è già stata decisa.'
      : "Richiesta scaduta: l'azione non è stata eseguita. Chiedi di nuovo all'agente se serve ancora.";
  };

  // Lo stato del server, poi la scelta fatta qui, poi il motivo per cui si è chiusa
  const shown = decision
    ? decision
    : sent
      ? { outcome: outcomeOfAction(sent.action), action: sent.action }
      : closed
        ? { outcome: gone ? ('gone' as const) : outcomeOfClosed(closed), action: undefined }
        : null;

  if (shown) {
    const row = (
      <DecidedApproval
        request={request}
        outcome={shown.outcome}
        action={shown.action}
        sending={!decision && sent?.sending}
        note={closedText()}
      />
    );
    return avatar ? <div className="max-w-3xl mr-auto pl-9 sm:pl-11 min-w-0">{row}</div> : row;
  }

  const card = (
    <PendingApproval request={request} secondsLeft={secondsLeft} deadline={deadline?.label ?? null} error={errorMsg} onDecide={decide} />
  );
  if (!avatar) return card;
  return (
    <div className="flex gap-2.5 sm:gap-3 max-w-3xl mr-auto">
      {avatar}
      <div className="flex flex-col stack-y-1.5 min-w-0 w-full sm:max-w-xl">
        {card}
        {children}
      </div>
    </div>
  );
};
