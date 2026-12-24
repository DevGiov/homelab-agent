import React, { useId, useState } from 'react';
import { Trash2 } from 'lucide-react';
import type { Threshold } from '../../../api/perception';
import { touchButtonClass, touchFieldClass, touchPrimaryClass } from '../touchStyles';
import { EMPTY_THRESHOLD, THRESHOLD_FIELDS, draftOfThresholds, parseThresholds, type ThresholdDraft } from './thresholds';

const MAX_MEASURES = 20;

interface ThresholdsProps {
  source: string;
  thresholds: Record<string, Threshold>;
  busy: boolean;
  /** Salva tutte le soglie; falso se il server non le ha prese. */
  onSave: (thresholds: Record<string, Threshold>) => Promise<boolean>;
}

/** Quando una misura (una temperatura, per esempio) conta: fuori da un intervallo, o se cambia di almeno tanto. */
export const Thresholds: React.FC<ThresholdsProps> = ({ source, thresholds, busy, onSave }) => {
  const id = useId();
  const [draft, setDraft] = useState<Record<string, ThresholdDraft> | null>(null);
  const [name, setName] = useState('');
  const [error, setError] = useState<string | null>(null);
  const shown = draft ?? draftOfThresholds(thresholds);

  const edit = (next: Record<string, ThresholdDraft>) => {
    setDraft(next);
    setError(null);
  };

  const add = () => {
    const measure = name.trim();
    if (!measure || Object.hasOwn(shown, measure)) return;
    edit({ ...shown, [measure]: EMPTY_THRESHOLD });
    setName('');
  };

  const save = async () => {
    const parsed = parseThresholds(shown);
    if (typeof parsed === 'string') {
      setError(parsed);
      return;
    }
    if (await onSave(parsed)) setDraft(null);
  };

  return (
    <details className="rounded-lg border border-border">
      <summary className="min-h-10 px-3 py-2.5 text-xs font-semibold text-fg cursor-pointer">Soglie</summary>
      <div className="p-3 pt-0 stack-y-3">
        <p className="text-xs text-fg-muted">
          Per le misure, come una temperatura: passano quando vanno sotto o sopra un valore, o quando cambiano di almeno
          tanto. Senza soglie passano a ogni cambio.
        </p>
        {Object.entries(shown).map(([measure, fields]) => (
          <fieldset key={measure} className="stack-y-1 min-w-0">
            <legend className="text-xs font-semibold text-fg [overflow-wrap:anywhere]">{measure}</legend>
            <div className="grid grid-cols-3 items-end gap-2">
              {THRESHOLD_FIELDS.map(([field, label]) => (
                <label key={field} className="stack-y-1 min-w-0 text-xs text-fg-muted">
                  <span className="block">{label}</span>
                  <input
                    inputMode="decimal"
                    value={fields[field]}
                    onChange={(e) => edit({ ...shown, [measure]: { ...fields, [field]: e.target.value } })}
                    className={touchFieldClass}
                  />
                </label>
              ))}
            </div>
            <button
              type="button"
              onClick={() => edit(Object.fromEntries(Object.entries(shown).filter(([other]) => other !== measure)))}
              aria-label={`Togli la misura ${measure}`}
              className={touchButtonClass}
            >
              <Trash2 size={14} aria-hidden="true" /> Togli
            </button>
          </fieldset>
        ))}
        {Object.keys(shown).length < MAX_MEASURES && (
          <div className="flex items-end gap-2">
            <label htmlFor={`${id}-name`} className="stack-y-1 flex-1 min-w-0 text-xs text-fg-muted">
              <span className="block">Nome di un'altra misura</span>
              <input id={`${id}-name`} value={name} maxLength={64} onChange={(e) => setName(e.target.value)} className={touchFieldClass} />
            </label>
            <button type="button" onClick={add} disabled={!name.trim()} className={touchButtonClass}>
              Aggiungi
            </button>
          </div>
        )}
        {error && <p role="alert" className="text-xs text-rose-400 [overflow-wrap:anywhere]">{error}</p>}
        {draft && (
          <button type="button" onClick={save} disabled={busy} aria-label={`Salva le soglie di ${source}`} className={touchPrimaryClass}>
            Salva le soglie
          </button>
        )}
      </div>
    </details>
  );
};
