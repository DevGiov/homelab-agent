import React, { useId } from 'react';
import { Loader2, SearchCheck } from 'lucide-react';
import type { ReviewStatus } from '../../api/review';
import { touchButtonClass, touchToggleClass } from '../settings/touchStyles';
import { Toggle } from '../Toggle';
import { whenText } from './proposalText';
import { useReview } from './useReview';

function statusText({ running, failed, enabled, last_run, conversations }: ReviewStatus): string {
  if (running) return "Sto rileggendo le conversazioni. L'elenco si aggiorna quando ho finito.";
  // Una revisione chiesta a mano non riparte da sola
  if (failed) return `L'ultima revisione non è finita: il modello non rispondeva. ${enabled ? "Ci riproverò un'altra notte." : 'Puoi riprovare adesso.'}`;
  if (!last_run) return 'Non ho ancora fatto nessuna revisione.';
  return `Ultima revisione finita ${whenText(last_run)}. Conversazioni lette: ${conversations}.`;
}

/** «Revisione»: l'assistente rilegge le conversazioni e propone correzioni (docs/review/REVIEW_DESIGN.md, sezione 5). */
export const ReviewBox: React.FC<{ onFinished: () => void }> = ({ onFinished }) => {
  const id = useId();
  const { status, starting, enabled, error, start, setEnabled } = useReview(onFinished);
  if (!status) return null;
  const busy = status.running || starting;

  return (
    <section aria-labelledby={`${id}-title`} className="rounded-xl border border-border bg-panel/60 p-3 stack-y-2 text-xs">
      <h3 id={`${id}-title`} className="text-sm font-semibold text-fg">
        Revisione
      </h3>
      <p className="text-fg-muted">Rilegge le tue conversazioni e ti propone correzioni. Le legge solo il modello locale, a casa.</p>
      <div className="flex flex-wrap items-center gap-x-5 gap-y-2">
        {/* `aria-disabled` e non `disabled`: premuto, il pulsante tiene il focus */}
        <button
          type="button"
          aria-disabled={busy}
          onClick={() => void start()}
          className={`${touchButtonClass} aria-disabled:opacity-50 aria-disabled:cursor-default`}
        >
          {busy ? <Loader2 size={14} className="animate-spin" aria-hidden="true" /> : <SearchCheck size={14} aria-hidden="true" />}
          Rivedi adesso
        </button>
        <div className="flex items-center gap-3">
          <label htmlFor={`${id}-weekly`} className="inline-flex items-center min-h-10 text-fg cursor-pointer">
            Ogni settimana
          </label>
          <Toggle
            id={`${id}-weekly`}
            label="Ogni settimana"
            checked={enabled}
            onChange={(on) => void setEnabled(on)}
            className={touchToggleClass}
          />
        </div>
      </div>
      <p role="status" className={`[overflow-wrap:anywhere] ${status.failed && !status.running ? 'text-amber-300' : 'text-fg-muted'}`}>
        {statusText(status)}
      </p>
      {error && (
        <p role="alert" className="rounded-lg border border-rose-800/60 bg-rose-950/40 p-2 text-rose-300 [overflow-wrap:anywhere]">
          {error}
        </p>
      )}
    </section>
  );
};
