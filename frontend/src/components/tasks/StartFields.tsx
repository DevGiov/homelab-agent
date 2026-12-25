import React, { useId } from 'react';
import { Loader2 } from 'lucide-react';
import type { ExecutorCliInfo } from '../../api/executors';
import type { BranchesState } from '../../hooks/useBranches';
import { inputClass, labelClass } from '../settings/providers/providerStyles';

// I campi comuni ai due modi di avviare un lavoro: il modulo "Nuovo lavoro esterno" e "Continua con un agente".

export const FieldError: React.FC<{ id?: string; children: React.ReactNode }> = ({ id, children }) =>
  children ? (
    <p id={id} role="alert" className="text-xs text-rose-300 [overflow-wrap:anywhere]">
      {children}
    </p>
  ) : null;

export const CliField: React.FC<{ clis: ExecutorCliInfo[]; value: string; onChange: (cli: string) => void; disabled: boolean; error: string | null }> = ({
  clis,
  value,
  onChange,
  disabled,
  error,
}) => {
  const id = useId();
  return (
    <div className="stack-y-1 min-w-0">
      <label htmlFor={id} className={labelClass}>
        Agente
      </label>
      <select id={id} value={value} onChange={(e) => onChange(e.target.value)} disabled={disabled} className={`${inputClass} cursor-pointer`}>
        {clis.map((c) => (
          <option key={c.id} value={c.id} className="bg-panel text-fg">
            {c.name}
          </option>
        ))}
      </select>
      {clis.length === 0 && <p className="text-xs text-amber-300">Nessun agente è acceso e disponibile sul runner.</p>}
      <FieldError>{error}</FieldError>
    </div>
  );
};

interface BaseProps {
  options: Array<{ value: string; label: string }>;
  value: string;
  onChange: (branch: string) => void;
  branches: BranchesState;
  disabled: boolean;
  error: string | null;
}

/** "Parti da": il ramo da cui il lavoro comincia. */
export const BaseField: React.FC<BaseProps> = ({ options, value, onChange, branches, disabled, error }) => {
  const id = useId();
  return (
    <div className="stack-y-1 min-w-0">
      <label htmlFor={id} className={labelClass}>
        Parti da
      </label>
      <select id={id} value={value} onChange={(e) => onChange(e.target.value)} disabled={disabled} className={`${inputClass} font-mono cursor-pointer`}>
        {options.map((o) => (
          <option key={o.value} value={o.value} className="bg-panel text-fg">
            {o.label}
          </option>
        ))}
      </select>
      {branches.loading && (
        <p role="status" className="flex items-center gap-1.5 text-xs text-fg-muted">
          <Loader2 size={12} className="animate-spin" aria-hidden="true" /> Carico i rami...
        </p>
      )}
      {branches.data && !branches.data.fetched && <p className="text-xs text-amber-300">Il remoto non risponde: l'elenco dei rami può essere vecchio.</p>}
      <FieldError>{error ?? (branches.error ? `Elenco dei rami non disponibile. ${branches.error}` : null)}</FieldError>
    </div>
  );
};

/** La pubblicazione alla fine: una casella, o una frase quando il repository è fra quelli approvati. */
export const PublishField: React.FC<{ approved: boolean; checked: boolean; onChange: (checked: boolean) => void; disabled: boolean }> = ({
  approved,
  checked,
  onChange,
  disabled,
}) =>
  approved ? (
    <p className="text-xs text-fg-muted">Si pubblica da solo: il repository è fra quelli approvati.</p>
  ) : (
    <label className="flex items-center gap-2 text-xs text-fg cursor-pointer">
      <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} disabled={disabled} className="accent-accent" />
      Pubblica il ramo alla fine
    </label>
  );
