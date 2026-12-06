import React from 'react';
import { ArrowLeft, ArrowRight, CheckCircle2, Loader2 } from 'lucide-react';
import { PHASE_LABELS, PROJECT_PHASES, nextPhase, previousPhase, type ProjectPhase } from '../../api/projects';
import { secondaryButtonClass } from '../settings/channels/channelStyles';

interface Props {
  phase: ProjectPhase;
  busy: boolean;
  /** I lavori del piano: da "Approvato" l'esecuzione parte solo con almeno uno. */
  itemCount: number;
  /** I lavori in corso: con almeno uno la fase non cambia, prima "Ferma l'esecuzione" (T-1). */
  runningItems?: number;
  onMove: (to: ProjectPhase) => void;
}

/** Le 8 fasi del progetto (la corrente evidenziata) con i pulsanti per spostarsi; verso "Approvato" il pulsante è "Approva il piano", da "Approvato" verso "In esecuzione" "Avvia il piano" (due strade che passano da `/approve`). */
export const PhaseBar: React.FC<Props> = ({ phase, busy, itemCount, runningItems = 0, onMove }) => {
  const current = PROJECT_PHASES.indexOf(phase);
  const prev = previousPhase(phase);
  const next = nextPhase(phase);
  const working = runningItems > 0;
  const workingHint = "Ci sono lavori in corso: ferma prima l'esecuzione";
  return (
    <section aria-label="Fasi" className="stack-y-2">
      <ol className="grid grid-cols-2 sm:grid-cols-4 xl:grid-cols-8 gap-1 text-xs">
        {PROJECT_PHASES.map((p, i) => (
          <li
            key={p}
            aria-current={i === current ? 'step' : undefined}
            className={`rounded-lg border px-2 py-1.5 flex items-center gap-1.5 min-w-0 ${
              i === current
                ? 'border-accent bg-accent text-accent-contrast font-semibold'
                : i < current
                  ? 'border-border bg-panel/60 text-fg'
                  : 'border-border text-fg-muted'
            }`}
          >
            {i < current && <CheckCircle2 size={12} className="shrink-0" aria-hidden="true" />}
            <span className="truncate">{PHASE_LABELS[p]}</span>
          </li>
        ))}
      </ol>
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          disabled={busy || !prev || working}
          onClick={() => prev && onMove(prev)}
          title={working ? workingHint : prev ? `Torna a "${PHASE_LABELS[prev]}"` : undefined}
          className={secondaryButtonClass}
        >
          <ArrowLeft size={12} aria-hidden="true" /> Fase precedente
        </button>
        <button
          type="button"
          disabled={busy || !next || working || (next === 'running' && itemCount === 0)}
          onClick={() => next && onMove(next)}
          title={working ? workingHint : next ? `Vai a "${PHASE_LABELS[next]}"` : phase === 'running' ? 'Verifica arriva da sola quando i lavori sono finiti' : undefined}
          className={next === 'approved' || next === 'running' ? 'flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-accent hover:bg-accent-hover text-accent-contrast text-xs font-semibold cursor-pointer disabled:opacity-40' : secondaryButtonClass}
        >
          {busy ? <Loader2 size={12} className="animate-spin" aria-hidden="true" /> : next === 'approved' || next === 'running' ? <CheckCircle2 size={12} aria-hidden="true" /> : <ArrowRight size={12} aria-hidden="true" />}{' '}
          {next === 'approved' ? 'Approva il piano' : next === 'running' ? 'Avvia il piano' : 'Fase successiva'}
        </button>
      </div>
    </section>
  );
};
