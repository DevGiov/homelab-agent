import React, { useEffect, useId, useRef, useState } from 'react';
import { ArrowLeft, FilePlus2, FileText, Loader2, Minimize2, Save, Trash2 } from 'lucide-react';
import type { ContextUsage } from '../../api/chat';
import type { ThreadContextState } from '../../hooks/useThreadContext';
import type { Confirm } from '../../hooks/useConfirm';
import { LABEL_NAMES, type SensitivityLabel } from '../../utils/sensitivity';
import {
  contextLevel,
  contextShare,
  gaugeAriaLabel,
  gaugeText,
  clockOf,
  formatTokens,
  partsOf,
  type ContextLevel,
} from '../../utils/contextUsage';

interface ContextGaugeProps {
  /** L'uso del contesto dell'ultimo turno (dalle sue metriche); null finché non c'è. */
  usage: ContextUsage | null;
  /** La finestra del modello scelto per il prossimo messaggio, se il catalogo la dichiara: vince su quella dell'ultimo turno. */
  modelWindow?: number | null;
  threadId: string | null;
  thread: ThreadContextState;
  incognito: boolean;
  /** Un turno è in corso: compattare adesso farebbe correre il riassunto contro la risposta. */
  turnRunning: boolean;
  /** Crea la conversazione dal riepilogo e la apre. */
  onNewChat: () => void;
  /** I numeri sono di prima di una compattazione a mano: si aggiornano al prossimo messaggio. */
  stale?: boolean;
  confirm: Confirm;
}

const LEVEL_STYLE: Record<ContextLevel, { text: string; bar: string }> = {
  normal: { text: 'text-accent-text', bar: 'bg-accent' },
  warning: { text: 'text-amber-400', bar: 'bg-amber-400' },
  critical: { text: 'text-rose-400', bar: 'bg-rose-500' },
};

/** "al 50%", ma "all'80%": nella soglia ammessa (50-95%) solo gli ottanta iniziano per vocale. */
const percentWithArticle = (percent: number) => (String(percent).startsWith('8') ? `all'${percent}%` : `al ${percent}%`);

const RING_RADIUS = 9;
const RING_LENGTH = 2 * Math.PI * RING_RADIUS;

const actionClass =
  'flex items-center gap-1.5 rounded-lg border border-border px-2.5 py-1.5 text-xs font-medium text-fg-muted hover:text-fg hover:border-accent/40 transition cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed disabled:hover:text-fg-muted disabled:hover:border-border';

/**
 * Il misuratore del contesto accanto al modello (W23): un anello con "18k / 57k" (solo "18k" senza finestra), colorato per
 * quota (normale, da 80% avviso, da 95% critico). Il pannello ha i blocchi del prompt, lo stato del riepilogo e le azioni
 * "Compatta ora", "Riepilogo" (vedi, modifica, azzera) e "Nuova chat dal riepilogo".
 */
export const ContextGauge: React.FC<ContextGaugeProps> = ({
  usage,
  modelWindow = null,
  threadId,
  thread,
  incognito,
  turnRunning,
  onNewChat,
  confirm,
  stale = false,
}) => {
  const [open, setOpen] = useState(false);
  const [view, setView] = useState<'main' | 'summary'>('main');
  const [draft, setDraft] = useState('');
  const panelId = useId();
  const buttonRef = useRef<HTMLButtonElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);

  const windowTokens = modelWindow ?? usage?.window ?? null;
  const used = usage?.used ?? 0;
  const share = contextShare(used, windowTokens);
  const level = contextLevel(share);
  const style = LEVEL_STYLE[level];
  const summary = thread.context?.summary ?? null;
  const parts = usage ? partsOf(usage) : [];
  const history = usage?.history;
  const omitted = history ? Math.max(history.unsummarized - history.in_prompt, 0) : 0;
  const blocked = thread.busy || incognito || !threadId;
  const autocompact = thread.context?.autocompact ?? null;
  const staleNote = 'numeri di prima della compattazione: si aggiornano al prossimo messaggio';

  useEffect(() => {
    if (!open) return;
    // La conferma ("Azzera") sta in un dialogo a parte: un clic o Esc lì non chiude il pannello sotto
    const inConfirm = (target: EventTarget | null) => target instanceof Element && target.closest('[role="alertdialog"]') !== null;
    const onPointer = (e: MouseEvent) => {
      const target = e.target as Node;
      if (!panelRef.current?.contains(target) && !buttonRef.current?.contains(target) && !inConfirm(target)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && document.querySelector('[role="alertdialog"]') === null) {
        setOpen(false);
        buttonRef.current?.focus();
      }
    };
    document.addEventListener('mousedown', onPointer);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onPointer);
      document.removeEventListener('keydown', onKey);
    };
  }, [open]);

  // Il riepilogo mostrato segue quello salvato (dopo "Compatta ora" o "Azzera"), finché non lo si sta scrivendo
  useEffect(() => {
    if (view === 'summary' && !summary) setView('main');
  }, [view, summary]);

  if (!usage && !windowTokens && !threadId) return null;

  const toggle = () => {
    setOpen((o) => !o);
    setView('main');
  };

  const openSummary = () => {
    setDraft(summary?.text ?? '');
    setView('summary');
  };

  const reset = async () => {
    const ok = await confirm({
      title: 'Azzerare il riepilogo?',
      message: 'I messaggi che copriva tornano nella finestra; il turno dopo può riassumerli di nuovo.',
      confirmLabel: 'Azzera',
    });
    if (ok && (await thread.resetSummary())) setView('main');
  };

  const label = LABEL_NAMES[(summary?.sensitivity ?? '') as SensitivityLabel];
  const percent = share === null ? null : Math.round(share * 100);

  return (
    // Senza `relative`: il pannello si ancora alla barra delle opzioni (che lo è), non al pulsante, così a 390 px resta nello schermo
    <div className="shrink-0">
      <button
        ref={buttonRef}
        type="button"
        onClick={toggle}
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-controls={open ? panelId : undefined}
        aria-label={usage || windowTokens ? gaugeAriaLabel(used, windowTokens) + (stale ? `; ${staleNote}` : '') : 'Contesto della conversazione'}
        title={usage || windowTokens ? gaugeAriaLabel(used, windowTokens) + (stale ? `; ${staleNote}` : '') : 'Contesto della conversazione'}
        data-testid="context-gauge"
        data-level={level}
        data-stale={stale || undefined}
        className={`flex items-center gap-1.5 rounded-lg border px-2 py-1 text-xs font-medium transition cursor-pointer ${
          open ? 'bg-accent/15 border-accent/40' : 'glass-card border-border hover:border-accent/40'
        } ${style.text} ${stale ? 'opacity-60' : ''}`}
      >
        <svg width="22" height="22" viewBox="0 0 22 22" aria-hidden="true" className="shrink-0 -rotate-90">
          <circle cx="11" cy="11" r={RING_RADIUS} fill="none" stroke="currentColor" strokeOpacity="0.2" strokeWidth="3" />
          <circle
            cx="11"
            cy="11"
            r={RING_RADIUS}
            fill="none"
            stroke="currentColor"
            strokeWidth="3"
            strokeLinecap="round"
            strokeDasharray={RING_LENGTH}
            strokeDashoffset={RING_LENGTH * (1 - Math.min(share ?? 0, 1))}
          />
        </svg>
        <span data-testid="context-gauge-text" className="tabular-nums whitespace-nowrap">
          {usage || windowTokens ? gaugeText(used, windowTokens) : '—'}
        </span>
      </button>

      {open && (
        <div
          ref={panelRef}
          id={panelId}
          role="dialog"
          aria-label="Contesto della conversazione"
          className="absolute bottom-full right-0 mb-2 z-50 w-[min(24rem,calc(100vw-2rem))] stack-y-3 rounded-xl border border-border p-3 text-xs text-fg shadow-2xl"
          style={{ backgroundColor: 'var(--panel)' }}
        >
          {view === 'main' ? (
            <>
              <div className="stack-y-1">
                <div className="flex items-baseline justify-between gap-2">
                  <span className="font-semibold">Contesto</span>
                  <span className={`tabular-nums font-semibold ${style.text}`} data-testid="context-panel-total">
                    {gaugeText(used, windowTokens)}
                    {percent !== null && ` (${percent}%)`}
                  </span>
                </div>
                {share !== null && (
                  <div className="relative h-1.5 rounded-full bg-border/60" aria-hidden="true">
                    <div className={`h-full rounded-full ${style.bar}`} style={{ width: `${Math.min(share, 1) * 100}%` }} />
                    {autocompact?.enabled && (
                      // La soglia della compattazione automatica: superata, il turno dopo riassume i messaggi più vecchi
                      <span
                        data-testid="context-threshold"
                        className="absolute -top-0.5 -bottom-0.5 w-0.5 rounded-full bg-fg/70"
                        style={{ left: `${autocompact.threshold * 100}%` }}
                      />
                    )}
                  </div>
                )}
                {windowTokens && autocompact && (
                  <p className="text-fg-muted" data-testid="context-autocompact">
                    {autocompact.enabled
                      ? `Compattazione automatica ${percentWithArticle(Math.round(autocompact.threshold * 100))} della finestra.`
                      : 'Compattazione automatica spenta.'}
                  </p>
                )}
                {stale && (
                  <p className="text-fg-muted" data-testid="context-stale">
                    Conversazione appena compattata: {staleNote}.
                  </p>
                )}
                {!windowTokens && <p className="text-fg-muted">Il provider non dichiara la finestra di contesto di questo modello.</p>}
                {usage?.estimated && <p className="text-fg-muted">Il provider non conta i token: il totale è una stima.</p>}
              </div>

              {parts.length > 0 ? (
                <ul className="stack-y-1" aria-label="Blocchi del prompt (stima)">
                  {parts.map(({ key, label: partLabel, tokens }) => (
                    <li key={key} className="flex items-center gap-2" data-testid={`context-part-${key}`}>
                      <span className="flex-1 min-w-0 truncate text-fg-muted">{partLabel}</span>
                      <span className="w-14 text-right tabular-nums">{formatTokens(tokens)}</span>
                      <span className="w-16 h-1 rounded-full bg-border/60 overflow-hidden shrink-0" aria-hidden="true">
                        <span className="block h-full bg-accent/70" style={{ width: `${Math.min(tokens / Math.max(used, 1), 1) * 100}%` }} />
                      </span>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="text-fg-muted">I blocchi del prompt compaiono dopo il primo turno.</p>
              )}

              {history && !history.autocompact && omitted > 0 && (
                <p className="rounded-lg border border-amber-500/40 bg-amber-500/10 p-2 text-amber-300" role="note">
                  Compattazione automatica spenta: {omitted} {omitted === 1 ? 'messaggio più vecchio non è' : 'messaggi più vecchi non sono'} nel prompt.
                </p>
              )}

              <div className="border-t border-border pt-2 stack-y-1.5">
                <div className="flex items-center gap-1.5 text-fg-muted" data-testid="context-summary-status">
                  <FileText size={12} aria-hidden="true" />
                  {summary ? (
                    <span>
                      Riepilogo: copre {summary.covered} {summary.covered === 1 ? 'messaggio' : 'messaggi'}
                      {summary.updated_at && `, aggiornato alle ${clockOf(summary.updated_at)}`}
                    </span>
                  ) : (
                    <span>Nessun riepilogo: la conversazione non è ancora stata compattata.</span>
                  )}
                </div>
                {incognito && <p className="text-fg-muted">In incognito la conversazione non ha un riepilogo.</p>}
                <div className="flex flex-wrap gap-1.5">
                  <button
                    type="button"
                    onClick={() => void thread.compact()}
                    disabled={blocked || turnRunning}
                    title={turnRunning ? 'Aspetta la fine del turno' : 'Riassume ora i messaggi vecchi (comando /compact)'}
                    className={actionClass}
                  >
                    {thread.busy ? <Loader2 size={12} className="animate-spin" aria-hidden="true" /> : <Minimize2 size={12} aria-hidden="true" />}
                    Compatta ora
                  </button>
                  <button type="button" onClick={openSummary} disabled={blocked || !summary} className={actionClass}>
                    <FileText size={12} aria-hidden="true" />
                    Riepilogo
                  </button>
                  <button type="button" onClick={onNewChat} disabled={blocked || !summary} className={actionClass}>
                    <FilePlus2 size={12} aria-hidden="true" />
                    Nuova chat dal riepilogo
                  </button>
                </div>
              </div>
            </>
          ) : (
            <div className="stack-y-2">
              <div className="flex items-center gap-2">
                <button type="button" onClick={() => setView('main')} aria-label="Torna al contesto" className="p-1 rounded-lg text-fg-muted hover:text-fg hover:bg-panel-hover cursor-pointer">
                  <ArrowLeft size={14} aria-hidden="true" />
                </button>
                <span className="font-semibold">Riepilogo</span>
                {label && <span className="ml-auto rounded-full border border-border px-2 py-0.5 text-fg-muted">Dati {label.toLowerCase()}</span>}
              </div>
              <textarea
                value={draft}
                onChange={(e) => setDraft(e.target.value)}
                rows={8}
                aria-label="Testo del riepilogo"
                disabled={thread.busy}
                className="w-full rounded-lg border border-border bg-input-bg p-2 text-xs text-fg resize-y"
              />
              <p className="text-fg-muted">
                L'agente legge questo testo al posto dei {summary?.covered ?? 0} messaggi che copre. Modificarlo non abbassa il livello dei dati.
              </p>
              <div className="flex flex-wrap gap-1.5">
                <button
                  type="button"
                  onClick={async () => {
                    if (await thread.saveSummary(draft)) setView('main');
                  }}
                  disabled={thread.busy || !draft.trim() || draft.trim() === summary?.text}
                  className={actionClass}
                >
                  <Save size={12} aria-hidden="true" />
                  Salva
                </button>
                <button type="button" onClick={reset} disabled={thread.busy || turnRunning} className={actionClass}>
                  <Trash2 size={12} aria-hidden="true" />
                  Azzera
                </button>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
};
