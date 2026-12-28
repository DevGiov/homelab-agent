import React, { useCallback, useEffect, useState } from 'react';
import { ShieldAlert, ShieldCheck, Check, X, Clock, RefreshCw, MessageSquare, Terminal } from 'lucide-react';
import { AutoReviewNote } from './security/AutoReviewNote';
import { useOnceCountdown } from '../hooks/useOnceCountdown';
import { clock } from '../utils/clock';
import { formatApiError } from '../utils/error';
import { isThingApproval } from '../utils/onceApproval';
import { listApprovals, resolveApproval, type ApprovalItem, type ApprovalAction, type ResolveApprovalResponse } from '../api/approvals';

interface ApprovalsPanelProps {
  /** threadId per filtrare le richieste (opzionale: vuoto = tutte) */
  threadId?: string | null;
  /** Chiamata dopo la decisione, con la risposta del backend: se il turno riprende (`resumed`) la chat si aggancia al suo stream. */
  onResolved?: (requestId: string, action: ApprovalAction, res: ResolveApprovalResponse) => void;
}

const formatAge = (sec: number) => {
  if (sec < 60) return `${sec}s`;
  return `${Math.floor(sec / 60)}m`;
};

interface PendingEntryProps {
  item: ApprovalItem;
  busy: boolean;
  expanded: boolean;
  onToggle: () => void;
  onResolve: (action: ApprovalAction) => void;
}

const PendingEntry: React.FC<PendingEntryProps> = ({ item, busy, expanded, onToggle, onResolve }) => {
  const isNet = Boolean(item.command_prefix?.startsWith('net:'));
  const isFlow = Boolean(item.command_prefix?.startsWith('flow:'));
  const isThing = isThingApproval(item.tool_name, item.command_prefix);
  // La domanda è una frase e va a capo; il nome di un tool resta su una riga
  const plainTitle = Boolean(item.question) && !isThing;
  // Cosa protetta: solo sì o no, finché c'è tempo
  const { secondsLeft } = useOnceCountdown({ requestId: item.request_id, commandPrefix: item.command_prefix, ageSeconds: item.age_seconds });
  const once = secondsLeft !== null;
  const expired = secondsLeft === 0;

  return (
    <div className="bg-amber-500/5 border border-amber-500/30 rounded-lg p-2.5 stack-y-2">
      <div className="flex items-center justify-between gap-2">
        <button onClick={onToggle} aria-expanded={expanded} className="flex-1 text-left min-w-0 cursor-pointer" title="Dettagli richiesta">
          <div className={`text-xs font-semibold text-amber-300 ${plainTitle ? '[overflow-wrap:anywhere]' : 'font-mono truncate'}`}>
            {isThing ? 'Azione da confermare' : item.question || item.tool_name}
          </div>
          {isThing && item.command_preview && (
            <div className="text-xs font-semibold text-fg mt-0.5 [overflow-wrap:anywhere]">{item.command_preview}</div>
          )}
          {/* Scheda unica: un motivo per riga (il tool e l'uscita di dati) */}
          {(item.risk_reason || '').split('\n').filter((line) => line.trim()).map((reason, i) => (
            // Per un'azione in casa per intero: dice chi la chiede (un dispositivo, un'automazione)
            <div key={i} className={`text-xs text-amber-200 mt-0.5 ${isThing ? '[overflow-wrap:anywhere]' : 'truncate'}`}>
              {reason}
            </div>
          ))}
          {item.auto_review && (
            <div className="mt-1">
              <AutoReviewNote review={item.auto_review} compact />
            </div>
          )}
          {!isThing && item.command_preview && (
            <div className="flex items-center gap-1 font-mono text-xs text-emerald-300 truncate mt-0.5">
              <Terminal size={9} />
              <span className="truncate">$ {item.command_preview}</span>
            </div>
          )}
          <div className="flex items-center gap-1 text-xs text-fg-muted mt-0.5">
            <Clock size={9} />
            <span>{formatAge(item.age_seconds)} fa</span>
            {item.mode && <span className="uppercase">· {item.mode}</span>}
          </div>
          {once && !expired && (
            <div role="timer" className="text-xs font-semibold text-amber-200">Scade tra {clock(secondsLeft)}</div>
          )}
          {isThing && <div className="text-xs text-fg-muted underline">Dettagli</div>}
        </button>
        {expired ? (
          <span role="status" className="shrink-0 text-xs font-semibold text-amber-200">Scaduta</span>
        ) : (
          <div className="flex flex-wrap items-center justify-end gap-1 shrink-0">
            <button
              onClick={() => onResolve('approve')}
              disabled={busy}
              className="flex items-center gap-1 px-2 py-1 min-h-10 md:min-h-0 rounded-md bg-emerald-600/20 border border-emerald-500/40 text-emerald-300 hover:bg-emerald-600/30 transition text-xs font-semibold disabled:opacity-50 cursor-pointer"
              title="Approva per una sola esecuzione"
            >
              <Check size={11} />
              Sì
            </button>
            {!isFlow && !once && (
              <button
                onClick={() => onResolve('approve_always')}
                disabled={busy}
                className="flex items-center gap-1 px-2 py-1 min-h-10 md:min-h-0 rounded-md bg-emerald-600/25 border border-emerald-500/60 text-emerald-200 hover:bg-emerald-600/30 transition text-xs font-bold disabled:opacity-50 cursor-pointer"
                title={
                  isNet
                    ? "Aggiungi l'host alla lista degli host ammessi"
                    : "Approva per sempre (salva nei permessi globali)"
                }
              >
                <ShieldCheck size={11} />
                Sempre
              </button>
            )}
            <button
              onClick={() => onResolve('deny')}
              disabled={busy}
              className="flex items-center gap-1 px-2 py-1 min-h-10 md:min-h-0 rounded-md bg-rose-600/20 border border-rose-500/40 text-rose-300 hover:bg-rose-600/30 transition text-xs font-semibold disabled:opacity-50 cursor-pointer"
              title="Rifiuta richiesta"
            >
              <X size={11} />
              No
            </button>
          </div>
        )}
      </div>

      {expanded && (
        <div className="stack-y-2 pt-1 border-t border-amber-500/20">
          {item.thread_id && !once && (
            <button
              onClick={() => onResolve('approve_thread')}
              disabled={busy}
              className="w-full flex items-center justify-center gap-1.5 px-2 py-1 rounded-md bg-sky-600/20 border border-sky-500/40 text-sky-200 hover:bg-sky-600/30 transition text-xs font-semibold disabled:opacity-50 cursor-pointer"
            >
              <MessageSquare size={11} />
              Approva per tutta questa chat
            </button>
          )}
          <pre className="bg-panel border border-border rounded-md p-2 text-xs font-mono text-fg-muted overflow-x-auto max-h-32">
            {JSON.stringify(item.arguments, null, 2)}
          </pre>
        </div>
      )}
    </div>
  );
};

export const ApprovalsPanel: React.FC<ApprovalsPanelProps> = ({ threadId, onResolved }) => {
  const [pending, setPending] = useState<ApprovalItem[]>([]);
  const [isLoading, setIsLoading] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [expandedId, setExpandedId] = useState<string | null>(null);
  // Perché l'ultima decisione non è passata, con le parole del server
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    setIsLoading(true);
    try {
      setPending(await listApprovals(threadId || undefined));
    } catch {
      setPending([]);
    } finally {
      setIsLoading(false);
    }
  }, [threadId]);

  useEffect(() => {
    refresh();
    // Polling ogni 10s per nuove richieste
    const t = setInterval(refresh, 10000);
    return () => clearInterval(t);
  }, [refresh]);

  const handleResolveAction = async (id: string, action: ApprovalAction) => {
    setBusyId(id);
    setError(null);
    try {
      const res = await resolveApproval(id, action);
      onResolved?.(id, action, res);
      await refresh();
    } catch (err) {
      setError(formatApiError(err, 'La decisione non è passata.'));
      await refresh();
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="glass-card border border-border rounded-xl p-3.5 stack-y-2">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-2 text-fg-muted text-xs">
          <ShieldAlert size={14} className="text-amber-400" />
          <span className="font-medium text-fg">
            Approvazioni in attesa
            {pending.length > 0 && (
              <span className="ml-1.5 inline-flex items-center justify-center px-1.5 py-0.5 rounded-full bg-amber-500/20 text-amber-300 text-xs font-bold">
                {pending.length}
              </span>
            )}
          </span>
        </div>
        <button
          onClick={refresh}
          className="p-1 text-fg-muted hover:text-fg transition rounded-sm cursor-pointer"
          title="Aggiorna le approvazioni"
        >
          <RefreshCw size={12} className={isLoading ? 'animate-spin' : ''} />
        </button>
      </div>

      {error && (
        <p role="alert" className="rounded-lg border border-rose-500/40 bg-rose-500/10 p-2 text-xs text-rose-300 [overflow-wrap:anywhere]">
          {error}
        </p>
      )}

      {pending.length === 0 ? (
        <p className="text-xs text-fg-muted italic">Nessuna approvazione in attesa.</p>
      ) : (
        <div className="stack-y-2">
          {pending.map((item) => (
            <PendingEntry
              key={item.request_id}
              item={item}
              busy={busyId === item.request_id}
              expanded={expandedId === item.request_id}
              onToggle={() => setExpandedId(expandedId === item.request_id ? null : item.request_id)}
              onResolve={(action) => handleResolveAction(item.request_id, action)}
            />
          ))}
        </div>
      )}
    </div>
  );
};
