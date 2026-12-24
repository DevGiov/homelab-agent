import React, { useId, type ReactNode } from 'react';
import { Loader2, RefreshCw, Save, Undo2 } from 'lucide-react';
import type { Confirm } from '../../../hooks/useConfirm';
import type { useSettingsSection } from '../../../hooks/useSettingsSection';
import { FieldHead } from '../channels/channelParts';
import { saveButtonClass, secondaryButtonClass } from '../channels/channelStyles';
import { inputClass } from '../providers/providerStyles';

type Section = ReturnType<typeof useSettingsSection>;

interface FieldProps {
  section: Section;
  field: string;
  label: string;
  hint: string;
  problem: string | null;
  numeric?: boolean;
  placeholder?: string;
}

/** Un campo di testo o numero di una sezione, con la sua origine, una riga di spiegazione e l'eventuale errore. */
export const SectionField: React.FC<FieldProps> = ({ section, field, label, hint, problem, numeric, placeholder }) => {
  const id = useId();
  return (
    <div className="stack-y-1 min-w-0">
      <FieldHead htmlFor={id} label={label} testKey={field} source={section.sourceOf(field)} onReset={() => section.resetField(field)} disabled={section.busy} />
      <input
        id={id}
        type="text"
        inputMode={numeric ? 'numeric' : 'url'}
        value={section.valueOf(field)}
        placeholder={placeholder}
        onChange={(e) => section.change(field, e.target.value)}
        disabled={section.busy}
        aria-invalid={problem ? true : undefined}
        aria-describedby={`${id}-hint`}
        className={`${inputClass} font-mono ${numeric ? 'max-w-32' : ''}`}
      />
      <p id={`${id}-hint`} className="text-xs text-fg-muted">
        {hint}
      </p>
      {problem && (
        <p role="alert" className="text-xs text-rose-300">
          {problem}
        </p>
      )}
    </div>
  );
};

interface CardProps {
  section: Section;
  confirm: Confirm;
  title: string;
  testId: string;
  /** La domanda prima di "Ripristina il .env". */
  resetMessage: string;
  invalid: boolean;
  children: ReactNode;
}

/** Il riquadro di una sezione: titolo, ricarica, i campi, salva e ripristina. */
export const SectionCard: React.FC<CardProps> = ({ section, confirm, title, testId, resetMessage, invalid, children }) => {
  const id = useId();
  const reset = async () => {
    if (await confirm({ message: resetMessage, confirmLabel: 'Ripristina' })) await section.resetAll();
  };
  return (
    <section className="bg-panel/70 border border-border rounded-xl p-3.5 stack-y-3" aria-labelledby={`${id}-title`} data-testid={testId}>
      <div className="flex items-center justify-between gap-3">
        <h3 id={`${id}-title`} className="text-xs font-semibold text-fg min-w-0">
          {title}
        </h3>
        <button
          type="button"
          onClick={section.reload}
          aria-label={`Ricarica «${title}»`}
          title="Ricarica"
          className="p-1.5 rounded-lg border border-border text-fg-muted hover:text-fg hover:bg-panel-hover shrink-0 cursor-pointer"
        >
          <RefreshCw size={13} aria-hidden="true" />
        </button>
      </div>

      {!section.settings ? (
        <p className="flex items-center gap-2 text-xs text-fg-muted">
          <Loader2 size={13} className="animate-spin" aria-hidden="true" /> Caricamento...
        </p>
      ) : (
        <>
          {children}
          <div className="flex flex-wrap items-center gap-2">
            <button type="button" onClick={section.save} disabled={!section.dirty || invalid || section.busy} aria-label={`Salva «${title}»`} className={saveButtonClass}>
              <Save size={12} aria-hidden="true" /> Salva
            </button>
            {section.dirty && <span className="text-xs text-fg-muted">Ci sono modifiche non salvate.</span>}
            <button type="button" onClick={reset} disabled={section.busy} aria-label={`Ripristina il .env di «${title}»`} className={`${secondaryButtonClass} ml-auto`}>
              <Undo2 size={12} aria-hidden="true" /> Ripristina il .env
            </button>
          </div>
        </>
      )}
    </section>
  );
};
