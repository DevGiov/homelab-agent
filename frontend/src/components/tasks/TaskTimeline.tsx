import React from 'react';
import { CheckCircle2, CircleSlash, Clock, Loader2, MessageSquarePlus, Pencil, ShieldAlert, Undo2, XCircle } from 'lucide-react';
import { taskStatusInfo, formatClock, formatMs, imagesLabel } from '../../utils/taskLabels';
import type { ApprovalItem, EffectItem, StepItem, TimelineItem } from '../../utils/taskTimeline';

interface TaskTimelineProps {
  items: TimelineItem[];
  /** La nota di avanzamento che il modello ha appena scritto, mentre il task lavora. */
  liveNote?: string | null;
  /** Come si mostra una richiesta di approvazione: la scheda con i pulsanti se aspetta, la riga con l'esito se è decisa. */
  renderApproval: (item: ApprovalItem) => React.ReactNode;
}

const STEP_STATE: Record<StepItem['state'], { label: string; icon: React.ReactNode }> = {
  running: { label: 'In corso', icon: <Loader2 size={14} className="text-accent-text shrink-0 mt-0.5 motion-safe:animate-spin" aria-hidden="true" /> },
  waiting: { label: 'Aspetta la tua approvazione', icon: <Clock size={14} className="text-amber-300 shrink-0 mt-0.5" aria-hidden="true" /> },
  done: { label: 'Riuscito', icon: <CheckCircle2 size={14} className="text-emerald-400 shrink-0 mt-0.5" aria-hidden="true" /> },
  failed: { label: 'Non riuscito', icon: <XCircle size={14} className="text-rose-400 shrink-0 mt-0.5" aria-hidden="true" /> },
  interrupted: { label: 'Interrotto', icon: <CircleSlash size={14} className="text-fg-muted shrink-0 mt-0.5" aria-hidden="true" /> },
};

const Time: React.FC<{ ts: string }> = ({ ts }) => (
  <time dateTime={ts} className="text-[11px] text-fg-muted tabular-nums shrink-0">
    {formatClock(ts)}
  </time>
);

const Step: React.FC<{ step: StepItem }> = ({ step }) => {
  const state = STEP_STATE[step.state];
  const icon = React.cloneElement(state.icon as React.ReactElement<Record<string, unknown>>, { 'aria-hidden': undefined, role: 'img', 'aria-label': state.label });
  // Il riassunto ripete il tool e gli argomenti: con l'anteprima degli argomenti si mostra quella, senza (un task più vecchio) il riassunto
  const detail = step.argsPreview ?? (step.summary !== step.tool ? step.summary : null);
  return (
    <li className="stack-y-1 min-w-0" data-testid="timeline-step" data-state={step.state}>
      {step.note && (
        <p className="text-xs text-fg [overflow-wrap:anywhere]" data-testid="step-note">
          {step.note}
        </p>
      )}
      <div className="flex items-start gap-2 min-w-0">
        {icon}
        <div className="min-w-0 flex-1 stack-y-1">
          <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
            <span className="font-mono text-xs text-fg [overflow-wrap:anywhere]">{step.tool}</span>
            {step.durationMs != null && <span className="text-[11px] text-fg-muted tabular-nums">{formatMs(step.durationMs)}</span>}
            {step.images != null && <span className="text-[11px] text-fg-muted" data-testid="step-images">{imagesLabel(step.images)}</span>}
            <Time ts={step.ts} />
          </div>
          {detail && <p className="font-mono text-[11px] text-fg-muted [overflow-wrap:anywhere]">{detail}</p>}
          {step.resultPreview && (
            <p className="font-mono text-[11px] text-fg-muted [overflow-wrap:anywhere]" data-testid="step-result">
              <span aria-hidden="true">→ </span>
              <span className="sr-only">Risultato: </span>
              {step.resultPreview}
            </p>
          )}
        </div>
      </div>
    </li>
  );
};

const Effect: React.FC<{ effect: EffectItem }> = ({ effect }) => (
  <li className="flex flex-wrap items-start gap-1.5 text-xs text-fg-muted [overflow-wrap:anywhere]" data-testid="timeline-effect">
    <Pencil size={14} className="text-accent-text shrink-0 mt-0.5" aria-hidden="true" />
    <span>Modifica: {effect.summary}</span>
    <span className="px-1.5 rounded-full border border-border text-[11px]">
      {effect.undone ? 'annullata' : effect.reversible ? 'annullabile' : 'da annullare a mano'}
    </span>
    {!effect.reversible && effect.note && <span>{effect.note}</span>}
    <Time ts={effect.ts} />
  </li>
);

/** Le righe della cronologia di un task, nell'ordine in cui il task le ha scritte. */
export const TaskTimeline: React.FC<TaskTimelineProps> = ({ items, liveNote, renderApproval }) => (
  <>
    <ol aria-label="Cronologia del task" className="stack-y-3">
      {items.map((item) => {
        switch (item.kind) {
          case 'step':
            return <Step key={item.key} step={item} />;
          case 'approval':
            return (
              <li key={item.key} className="min-w-0" data-testid="timeline-approval">
                <div className="flex items-start gap-2 min-w-0">
                  <ShieldAlert size={14} className="text-amber-300 shrink-0 mt-0.5" aria-hidden="true" />
                  <div className="min-w-0 flex-1">{renderApproval(item)}</div>
                </div>
              </li>
            );
          case 'effect':
            return <Effect key={item.key} effect={item} />;
          case 'note':
            return (
              <li key={item.key} className="flex items-start gap-2 text-xs text-fg [overflow-wrap:anywhere]" data-testid="timeline-note">
                <MessageSquarePlus size={14} className="text-accent-text shrink-0 mt-0.5" aria-hidden="true" />
                <span className="min-w-0">
                  Tua nota: {item.text} <Time ts={item.ts} />
                </span>
              </li>
            );
          case 'revert':
            return (
              <li key={item.key} className="flex items-start gap-2 text-xs text-fg-muted [overflow-wrap:anywhere]">
                {item.ok ? <Undo2 size={14} className="text-emerald-400 shrink-0 mt-0.5" aria-hidden="true" /> : <XCircle size={14} className="text-rose-400 shrink-0 mt-0.5" aria-hidden="true" />}
                <span>{item.ok ? `Annullata: ${item.tool}` : `Non annullata: ${item.tool}${item.error ? ` — ${item.error}` : ''}`}</span>
              </li>
            );
          case 'status':
            return (
              <li key={item.key} className="flex flex-wrap items-center gap-x-2 text-[11px] text-fg-muted [overflow-wrap:anywhere]" data-testid="timeline-status">
                <span>Stato: {taskStatusInfo(item.status).label}</span>
                {item.reason && <span>({item.reason})</span>}
                <Time ts={item.ts} />
              </li>
            );
        }
      })}
    </ol>
    {liveNote && (
      <p className="mt-3 text-xs text-fg [overflow-wrap:anywhere]" aria-live="polite" data-testid="live-note">
        <Loader2 size={12} className="inline mr-1 text-accent-text motion-safe:animate-spin" aria-hidden="true" />
        {liveNote}
      </p>
    )}
  </>
);
