import React, { useEffect, useState } from 'react';
import {
  ShieldAlert,
  ShieldCheck,
  Check,
  X,
  Terminal,
  MessageSquare,
  AlertTriangle,
  Loader2,
  ChevronDown,
  ChevronUp,
} from 'lucide-react';
import { resolveApproval, type ApprovalAction, type ResolveApprovalResponse } from '../api/approvals';
import { useOnceCountdown } from '../hooks/useOnceCountdown';
import { clock } from '../utils/clock';
import { alwaysAsks, isOnce, isThingApproval } from '../utils/onceApproval';
import { closedFromError, closedMessage, formatApprovalDeadline, type ClosedApproval } from '../utils/approvalCard';
import { formatApiError } from '../utils/error';
import { describeDestination, parseFlowCapability } from '../utils/sensitivity';
import type { AutoReview } from '../api/security';
import { AutoReviewNote } from './security/AutoReviewNote';
import { SensitivityChip } from './sensitivity/SensitivityChip';

/** Il motivo dell'uscita di dati in una scheda unica (tool e uscita di dati insieme): una riga che comincia così. */
const DATA_EXIT_REASON_PREFIX = 'Uscita di dati: ';

/**
 * I motivi di una richiesta, uno per riga. Quando la stessa chiamata chiede anche l'uscita di dati, il backend aggiunge
 * una riga che comincia con DATA_EXIT_REASON_PREFIX: `dataExit` è quella riga, senza il prefisso.
 */
function splitApprovalReasons(riskReason?: string | null): { reasons: string[]; dataExit: string | null } {
  const lines = (riskReason || '').split('\n').map((l) => l.trim()).filter(Boolean);
  const exitLine = lines.find((l) => l.startsWith(DATA_EXIT_REASON_PREFIX));
  return {
    reasons: lines.filter((l) => l !== exitLine),
    dataExit: exitLine ? exitLine.slice(DATA_EXIT_REASON_PREFIX.length) : null,
  };
}

export interface InlineApprovalCardProps {
  requestId: string;
  toolName: string;
  argumentsData?: Record<string, any>;
  commandPreview?: string;
  commandPrefix?: string;
  riskReason?: string;
  /** Parere del revisore della modalità Auto, se la richiesta ne ha uno. */
  autoReview?: AutoReview | null;
  /** Scadenza ISO della richiesta: la scheda la mostra e, passata, si chiude da sola. */
  expiresAt?: string | null;
  threadId?: string | null;
  isResolvedInitially?: boolean;
  resolvedActionInitially?: string;
  onResolved?: (action: ApprovalAction, result: ResolveApprovalResponse) => void;
}

export const InlineApprovalCard: React.FC<InlineApprovalCardProps> = ({
  requestId,
  toolName,
  argumentsData,
  commandPreview,
  commandPrefix,
  riskReason,
  autoReview,
  expiresAt,
  threadId: _threadId,
  isResolvedInitially = false,
  resolvedActionInitially,
  onResolved,
}) => {
  const [isLoading, setIsLoading] = useState<boolean>(false);
  const [activeAction, setActiveAction] = useState<ApprovalAction | null>(null);
  // Decisa da questa scheda, o dal pannello laterale (il messaggio la segna decisa e ce lo dice dalle props)
  const [resolvedHere, setResolved] = useState<boolean>(false);
  const [resolvedActionHere, setResolvedAction] = useState<string | null>(null);
  const resolved = resolvedHere || isResolvedInitially;
  const resolvedAction = resolvedActionHere || resolvedActionInitially || null;
  const [resolvedResult, setResolvedResult] = useState<any | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  // Chiusa dal backend (404 / 409 già risolta / 410): i pulsanti restano visibili ma disabilitati
  const [closedByServer, setClosedByServer] = useState<ClosedApproval | null>(null);
  const [now, setNow] = useState<Date>(() => new Date());
  const [isArgsExpanded, setIsArgsExpanded] = useState<boolean>(false);

  const handleResolve = async (action: ApprovalAction) => {
    setIsLoading(true);
    setActiveAction(action);
    setErrorMsg(null);
    try {
      const res = await resolveApproval(requestId, action);
      setResolved(true);
      setResolvedAction(action);
      if (res.result) {
        setResolvedResult(res.result);
      }
      onResolved?.(action, res);
    } catch (err: any) {
      const closed = closedFromError(err);
      if (closed) {
        setClosedByServer(closed);
        setNow(new Date());
        return;
      }
      const msg = formatApiError(err, 'Errore durante la risoluzione');
      setErrorMsg(msg);
    } finally {
      setIsLoading(false);
      setActiveAction(null);
    }
  };

  const previewCmd =
    commandPreview ||
    (argumentsData?.command as string) ||
    (argumentsData?.cmd as string) ||
    null;

  const displayPrefix = commandPrefix || (previewCmd ? previewCmd.split(/\s+/).slice(0, 2).join(' ') : null);
  const isNetRequest = Boolean(commandPrefix?.startsWith('net:'));
  // Uscita di dati (sensibilità): si autorizza una volta o per questa chat, mai per sempre
  const isFlowRequest = Boolean(commandPrefix?.startsWith('flow:'));
  const flow = parseFlowCapability(commandPrefix);
  const netHost = isNetRequest ? commandPrefix!.slice(4).trim() : null;
  // Scheda unica: il tool chiede conferma e la stessa chiamata farebbe uscire dati. Un "Sì" vale per entrambe
  const { reasons, dataExit } = splitApprovalReasons(riskReason);
  const combined = !isFlowRequest && dataExit !== null;
  // Codice (es. python_interpreter fuori sandbox) invece di un comando shell
  const isCodePreview = !argumentsData?.command && !argumentsData?.cmd && typeof argumentsData?.code === 'string';
  // Un'azione su una cosa della casa: si mostra la frase, e per una cosa protetta si può solo dire sì (una volta) o no
  const isThing = isThingApproval(toolName, commandPrefix);
  const once = isOnce(commandPrefix);
  const { secondsLeft, gone } = useOnceCountdown({ requestId, commandPrefix, expiresAt, askServer: true, done: resolved || closedByServer !== null });
  // Per una richiesta `once:` l'orologio del browser non conta: conta il tempo passato da quando è arrivata
  const deadlineMs = expiresAt && !once ? new Date(expiresAt).getTime() : NaN;
  const deadline = expiresAt && !once && !resolved ? formatApprovalDeadline(expiresAt, now) : null;
  const closed: ClosedApproval | null =
    closedByServer ?? (deadline?.expired || secondsLeft === 0 ? { code: 'expired', expiresAt } : null);
  const closedText = () => {
    if (!once) return closedMessage(closed!, now, expiresAt);
    if (closedByServer) return closedByServer.message ?? closedMessage(closedByServer, now);
    return gone
      ? 'Questa richiesta non è più in attesa: è scaduta o è già stata decisa.'
      : "Richiesta scaduta: l'azione non è stata eseguita. Chiedi di nuovo all'agente se serve ancora.";
  };

  // La scheda passa a "scaduta" quando arriva la scadenza mentre è a schermo
  useEffect(() => {
    if (resolved || closedByServer || !Number.isFinite(deadlineMs)) return;
    const delay = deadlineMs - Date.now();
    if (delay < 0) return;
    const timer = setTimeout(() => setNow(new Date()), Math.min(delay + 1, 2_147_483_647));
    return () => clearTimeout(timer);
  }, [deadlineMs, resolved, closedByServer, now]);

  return (
    <div className="my-3 overflow-hidden rounded-xl border border-amber-500/40 bg-amber-950/20 backdrop-blur-md shadow-lg transition-all duration-200">
      {/* Header bar */}
      <div className="flex items-center justify-between gap-2 border-b border-amber-500/30 bg-amber-500/10 px-4 py-2.5">
        <div className="flex items-center gap-2 min-w-0">
          <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-amber-500/20 text-amber-300">
            <ShieldAlert size={16} />
          </div>
          <div className="min-w-0">
            <h3 className="text-xs font-semibold text-amber-200 truncate">
              {isThing
                ? 'Serve la tua conferma'
                : flow
                ? 'Uscita di dati: serve la tua conferma'
                : combined
                  ? 'Autorizzazione Tool e uscita di dati'
                  : 'Autorizzazione Tool Richiesta (Guardrail)'}
            </h3>
            <div className="text-xs text-amber-300 font-mono">
              ID: {requestId}
            </div>
            {deadline && !closedByServer && (
              <div className="text-xs text-amber-200">{deadline.label}</div>
            )}
            {secondsLeft !== null && secondsLeft > 0 && (
              <div role="timer" className="text-xs font-semibold text-amber-200">Scade tra {clock(secondsLeft)}</div>
            )}
          </div>
        </div>
        {!isThing && (
          <span className="shrink-0 rounded-full border border-amber-500/40 bg-amber-500/20 px-2.5 py-0.5 font-mono text-xs font-bold text-amber-300">
            {toolName}
          </span>
        )}
      </div>

      {/* Card Content */}
      <div className="p-4 stack-y-3">
        {/* Uscita di dati: dove andrebbero e con quale etichetta */}
        {flow && (
          <div className="flex flex-wrap items-center gap-2 text-xs text-fg">
            <span>
              Destinazione: <strong>{describeDestination(flow.destination)}</strong>
            </span>
            <SensitivityChip tag={{ label: flow.label }} always />
          </div>
        )}

        {/* Risk motivation */}
        {reasons.map((reason, i) => (
          <div key={i} className="flex items-start gap-2 text-xs text-amber-200 bg-amber-500/10 border border-amber-500/20 rounded-lg p-2.5">
            <AlertTriangle size={15} className="shrink-0 mt-0.5 text-amber-400" />
            {/* Sempre per intero: dice chi la chiede (un dispositivo, un'automazione) */}
            <span className="min-w-0 [overflow-wrap:anywhere]">{reason}</span>
          </div>
        ))}

        <AutoReviewNote review={autoReview} />

        {/* Scheda unica: il secondo motivo, l'uscita di dati */}
        {combined && (
          <div data-testid="data-exit-reason" className="flex items-start gap-2 text-xs text-amber-200 bg-amber-500/10 border border-amber-500/20 rounded-lg p-2.5">
            <ShieldAlert size={15} className="shrink-0 mt-0.5 text-amber-400" />
            <span>
              <strong>Uscita di dati:</strong> {dataExit} Il "Sì" vale anche per questa uscita; "sempre" la autorizza solo
              per questa chat.
            </span>
          </div>
        )}

        {isThing && previewCmd && (
          <p data-testid="thing-sentence" className="rounded-lg border border-border/80 bg-bg/60 p-3 text-sm font-semibold text-fg [overflow-wrap:anywhere]">
            {previewCmd}
          </p>
        )}

        {/* Command Terminal Preview */}
        {previewCmd && !isThing && (
          <div className="rounded-lg border border-border/80 bg-bg/60 p-3 font-mono text-xs text-emerald-400 overflow-x-auto shadow-inner">
            <div className="flex items-center justify-between gap-2 mb-1.5 text-xs text-fg-muted select-none">
              <span className="flex items-center gap-1.5">
                <Terminal size={12} className="text-accent-text" />
                {flow ? 'Testo che uscirebbe:' : isCodePreview ? 'Codice proposto:' : 'Comando shell proposto:'}
              </span>
              {displayPrefix && !flow && (
                <span className="text-fg-muted">
                  Prefisso: <code className="text-emerald-300 font-semibold">{displayPrefix}</code>
                </span>
              )}
            </div>
            <div className="whitespace-pre-wrap break-all select-all font-semibold">
              {isCodePreview ? previewCmd : `$ ${previewCmd}`}
            </div>
          </div>
        )}

        {/* Arguments Toggle */}
        {argumentsData && Object.keys(argumentsData).length > 0 && (
          <div>
            <button
              onClick={() => setIsArgsExpanded(!isArgsExpanded)}
              aria-expanded={isArgsExpanded}
              className={`flex items-center gap-1.5 text-xs text-fg-muted hover:text-fg transition cursor-pointer ${isThing ? 'min-h-10' : ''}`}
            >
              {isArgsExpanded ? <ChevronUp size={13} /> : <ChevronDown size={13} />}
              <span>{isThing ? 'Dettagli' : isArgsExpanded ? 'Nascondi parametri completi' : 'Mostra parametri completi'}</span>
            </button>
            {isArgsExpanded && (
              <pre className="mt-2 rounded-lg border border-border bg-panel/90 p-2.5 font-mono text-xs text-fg-muted overflow-x-auto max-h-48">
                {JSON.stringify(argumentsData, null, 2)}
              </pre>
            )}
          </div>
        )}

        {/* Error message */}
        {errorMsg && (
          <div role="alert" className="flex items-center gap-2 rounded-lg border border-rose-500/40 bg-rose-500/10 p-2.5 text-xs text-rose-300">
            <X size={15} className="shrink-0" />
            <span>{errorMsg}</span>
          </div>
        )}

        {/* Resolved Status Banner */}
        {resolved ? (
          <div role="status" className="pt-1">
            {resolvedAction === 'deny' && (
              <div className="flex items-center gap-2 rounded-lg border border-rose-500/40 bg-rose-500/10 p-2.5 text-xs font-medium text-rose-300">
                <X size={16} className="shrink-0 text-rose-400" />
                <span>{isThing ? "Rifiutata: l'azione non è stata fatta." : "Esecuzione rifiutata dall'utente. Il tool non è stato eseguito."}</span>
              </div>
            )}
            {resolvedAction === 'approve' && (
              <div className="flex items-center gap-2 rounded-lg border border-emerald-500/40 bg-emerald-500/10 p-2.5 text-xs font-medium text-emerald-300">
                <Check size={16} className="shrink-0 text-emerald-400" />
                <span>
                  {isThing
                    ? 'Confermata: vale per questa sola volta.'
                    : combined
                    ? "Tool e uscita di dati autorizzati per questa sola chiamata."
                    : 'Tool autorizzato ed eseguito per questa sola chiamata.'}
                </span>
              </div>
            )}
            {resolvedAction === 'approve_thread' && (
              <div className="flex items-center gap-2 rounded-lg border border-sky-500/40 bg-sky-500/10 p-2.5 text-xs font-medium text-sky-300">
                <MessageSquare size={16} className="shrink-0 text-sky-400" />
                <span>
                  {isThing
                    ? 'Confermata: in questa chat non te lo chiedo più per la stessa azione.'
                    : flow
                    ? `Invio a ${describeDestination(flow.destination)} autorizzato per questa conversazione, per dati fino a questo livello (non dopo aver letto contenuto non attendibile).`
                    : `Tool autorizzato per l'intera conversazione corrente${displayPrefix ? ` (prefisso: "${displayPrefix}")` : ''}${combined ? ", con l'uscita di dati (non dopo aver letto contenuto non attendibile)" : ''}.`}
                </span>
              </div>
            )}
            {resolvedAction === 'approve_always' && (
              <div className="flex items-center gap-2 rounded-lg border border-emerald-500/40 bg-emerald-500/10 p-2.5 text-xs font-medium text-emerald-300">
                <ShieldCheck size={16} className="shrink-0 text-emerald-400" />
                <span>
                  {isThing
                    ? 'Confermata: non te lo chiedo più per la stessa azione.'
                    : isNetRequest
                    ? `Host ${netHost} aggiunto agli host ammessi (modificabili in Impostazioni > Sicurezza).`
                    : `Tool autorizzato permanentemente${displayPrefix ? ` per "${displayPrefix}"` : ''} (salvato nei permessi globali)${combined ? "; l'uscita di dati vale solo per questa conversazione" : ''}.`}
                </span>
              </div>
            )}

            {/* Execution Result summary if available */}
            {resolvedResult && (
              <div className="mt-2.5 rounded-lg border border-border bg-panel p-2.5 text-xs text-fg-muted overflow-x-auto max-h-48">
                <div className="text-xs font-semibold text-fg mb-1">Risultato esecuzione:</div>
                <pre className="font-mono">{typeof resolvedResult === 'string' ? resolvedResult : JSON.stringify(resolvedResult, null, 2)}</pre>
              </div>
            )}
          </div>
        ) : (
          /* The 4 Action Buttons */
          <div className="stack-y-2 pt-1">
            {closed ? (
              <div role="status" className="flex items-center gap-2 rounded-lg border border-amber-500/40 bg-amber-500/10 p-2.5 text-xs font-medium text-amber-200">
                <AlertTriangle size={16} className="shrink-0 text-amber-300" />
                <span>{closedText()}</span>
              </div>
            ) : (
              <div className="text-xs font-medium text-fg-muted">
                {isThing ? "Vuoi che l'agente lo faccia?" : 'Scegli come procedere per questo tool:'}
              </div>
            )}
            {!(once && closed) && (
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
              {/* Option 1: No (Rifiuta) */}
              <button
                onClick={() => handleResolve('deny')}
                disabled={isLoading || closed !== null}
                className="flex items-center justify-center gap-2 rounded-lg border border-rose-500/50 bg-rose-600/20 px-3 py-2.5 text-xs font-semibold text-rose-200 hover:bg-rose-600/30 hover:border-rose-500 transition disabled:opacity-50 cursor-pointer shadow-xs"
              >
                {isLoading && activeAction === 'deny' ? (
                  <Loader2 size={14} className="animate-spin" />
                ) : (
                  <X size={14} className="text-rose-400" />
                )}
                <span>No (Rifiuta)</span>
              </button>

              {/* Option 2: Sì (Una volta) */}
              <button
                onClick={() => handleResolve('approve')}
                disabled={isLoading || closed !== null}
                className="flex items-center justify-center gap-2 rounded-lg border border-border bg-panel-header/60 px-3 py-2.5 text-xs font-semibold text-fg hover:bg-panel-header hover:border-accent/40 transition disabled:opacity-50 cursor-pointer shadow-xs"
              >
                {isLoading && activeAction === 'approve' ? (
                  <Loader2 size={14} className="animate-spin" />
                ) : (
                  <Check size={14} className="text-emerald-400" />
                )}
                <span>Sì (Una volta)</span>
              </button>

              {/* Option 3: Sì (In questa chat per &cmd); assente, come la 4, se la richiesta vale una volta sola */}
              {!once && !alwaysAsks(toolName) && (
              <button
                onClick={() => handleResolve('approve_thread')}
                disabled={isLoading || closed !== null}
                className="flex items-center justify-center gap-2 rounded-lg border border-sky-500/50 bg-sky-600/20 px-3 py-2.5 text-xs font-semibold text-sky-200 hover:bg-sky-600/30 hover:border-sky-500 transition disabled:opacity-50 cursor-pointer shadow-xs text-center"
                title="Consenti per tutti i turni di questa conversazione senza chiedere altre conferme"
              >
                {isLoading && activeAction === 'approve_thread' ? (
                  <Loader2 size={14} className="animate-spin" />
                ) : (
                  <MessageSquare size={14} className="text-sky-400 shrink-0" />
                )}
                <span className="truncate">
                  {isFlowRequest || isThing ? 'Sì, in questa chat' : `Sì, in questa chat ${displayPrefix ? `(${displayPrefix})` : ''}`}
                </span>
              </button>
              )}

              {/* Option 4: Sì (Sempre per &cmd / Host ammesso per net:); assente per le uscite di dati */}
              {!isFlowRequest && !once && !alwaysAsks(toolName) && (
              <button
                onClick={() => handleResolve('approve_always')}
                disabled={isLoading || closed !== null}
                className="flex items-center justify-center gap-2 rounded-lg border border-emerald-500/50 bg-emerald-600/20 px-3 py-2.5 text-xs font-bold text-emerald-200 hover:bg-emerald-600/30 hover:border-emerald-500 transition disabled:opacity-50 cursor-pointer shadow-xs text-center"
                title={
                  isNetRequest
                    ? "Aggiungi l'host alla lista degli host ammessi"
                    : "Salva autorizzazione persistente: non verrà mai più richiesta per questo comando"
                }
              >
                {isLoading && activeAction === 'approve_always' ? (
                  <Loader2 size={14} className="animate-spin" />
                ) : (
                  <ShieldCheck size={14} className="text-emerald-400 shrink-0" />
                )}
                <span className="truncate">
                  {isNetRequest
                    ? `Sì, aggiungi ${netHost} agli ammessi`
                    : isThing
                    ? 'Sì, sempre'
                    : `Sì, sempre ${displayPrefix ? `(${displayPrefix})` : `(${toolName})`}`}
                </span>
              </button>
              )}
            </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
};
