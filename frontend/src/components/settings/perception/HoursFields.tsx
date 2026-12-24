import React, { useId } from 'react';
import { touchButtonClass, touchFieldClass } from '../touchStyles';
import type { Hours } from './hours';

interface HoursFieldsProps {
  legend: string;
  help: string;
  value: Hours;
  onChange: (value: Hours) => void;
  error?: string;
  disabled?: boolean;
}

export const HoursFields: React.FC<HoursFieldsProps> = ({ legend, help, value, onChange, error, disabled }) => {
  const id = useId();
  const overnight = value.start && value.end && value.start > value.end;
  return (
    <fieldset className="stack-y-1 min-w-0" disabled={disabled}>
      <legend className="text-xs font-semibold text-fg">{legend}</legend>
      <p id={`${id}-help`} className="text-xs text-fg-muted">{help}</p>
      <div className="flex flex-wrap items-end gap-2">
        {([['start', 'Dalle'], ['end', 'Alle']] as const).map(([field, label]) => (
          <div key={field} className="stack-y-1 flex-1 min-w-24">
            <label htmlFor={`${id}-${field}`} className="text-xs text-fg-muted">{label}</label>
            <input
              id={`${id}-${field}`}
              type="time"
              value={value[field]}
              aria-describedby={`${id}-help`}
              onChange={(e) => onChange({ ...value, [field]: e.target.value })}
              className={touchFieldClass}
            />
          </div>
        ))}
        {(value.start || value.end) && (
          <button type="button" onClick={() => onChange({ start: '', end: '' })} aria-label={`Togli gli orari: ${legend}`} className={touchButtonClass}>
            Togli
          </button>
        )}
      </div>
      {overnight && <p className="text-xs text-fg-muted">Fino alle {value.end} del giorno dopo.</p>}
      {error && <p role="alert" className="text-xs text-rose-400 [overflow-wrap:anywhere]">{error}</p>}
    </fieldset>
  );
};
