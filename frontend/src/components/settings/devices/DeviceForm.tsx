import React, { useId, useState } from 'react';
import type { Device, DeviceFields, DeviceKind } from '../../../api/devices';
import { touchButtonClass, touchFieldClass, touchPrimaryClass } from '../touchStyles';
import { CLEARANCES, CLEARANCE_HELP, INPUTS, KINDS, KIND_DEFAULTS, OUTPUTS } from './deviceLabels';

const NEW_DEVICE: DeviceFields = { name: '', room: '', kind: 'speaker', enabled: true, ...KIND_DEFAULTS.speaker };

interface ChoiceGroupProps<T extends string> {
  legend: string;
  options: Array<[T, string]>;
  chosen: T[];
  onChange: (chosen: T[]) => void;
}

function ChoiceGroup<T extends string>({ legend, options, chosen, onChange }: ChoiceGroupProps<T>) {
  return (
    <fieldset>
      <legend className="text-xs font-medium text-fg-muted">{legend}</legend>
      <div className="flex flex-wrap gap-x-4">
        {options.map(([value, label]) => (
          <label key={value} className="flex items-center gap-2 min-h-10 text-xs text-fg cursor-pointer">
            <input
              type="checkbox"
              checked={chosen.includes(value)}
              onChange={(e) => onChange(options.map(([v]) => v).filter((v) => (v === value ? e.target.checked : chosen.includes(v))))}
              className="h-5 w-5 accent-accent"
            />
            {label}
          </label>
        ))}
      </div>
    </fieldset>
  );
}

interface DeviceFormProps {
  /** Il dispositivo da modificare; senza, se ne aggiunge uno. */
  device?: Device;
  busy: boolean;
  onSubmit: (fields: DeviceFields) => void;
  onCancel: () => void;
}

export const DeviceForm: React.FC<DeviceFormProps> = ({ device, busy, onSubmit, onCancel }) => {
  const id = useId();
  const [fields, setFields] = useState<DeviceFields>(() => {
    if (!device) return NEW_DEVICE;
    const { name, room, kind, inputs, outputs, clearance, enabled } = device;
    return { name, room, kind, inputs, outputs, clearance, enabled };
  });
  const set = (change: Partial<DeviceFields>) => setFields((current) => ({ ...current, ...change }));
  const named = fields.name.trim() !== '';

  return (
    <form
      aria-label={device ? `Modifica ${device.name}` : 'Nuovo dispositivo'}
      onSubmit={(e) => {
        e.preventDefault();
        if (named) onSubmit(fields);
      }}
      className="rounded-xl border border-border bg-panel/60 p-3 stack-y-3"
    >
      <div>
        <label htmlFor={`${id}-name`} className="text-xs font-medium text-fg-muted">
          Nome
        </label>
        <input id={`${id}-name`} value={fields.name} maxLength={60} onChange={(e) => set({ name: e.target.value })} className={touchFieldClass} placeholder="Altoparlante della cucina" />
      </div>
      <div>
        <label htmlFor={`${id}-room`} className="text-xs font-medium text-fg-muted">
          Stanza (facoltativa)
        </label>
        <input id={`${id}-room`} value={fields.room} maxLength={60} onChange={(e) => set({ room: e.target.value })} className={touchFieldClass} placeholder="Cucina" />
      </div>
      <div>
        <label htmlFor={`${id}-kind`} className="text-xs font-medium text-fg-muted">
          Tipo
        </label>
        <select
          id={`${id}-kind`}
          value={fields.kind}
          onChange={(e) => {
            const kind = e.target.value as DeviceKind;
            // Un dispositivo nuovo prende i valori del tipo; uno che c'è già tiene i suoi
            set(device ? { kind } : { kind, ...KIND_DEFAULTS[kind] });
          }}
          className={touchFieldClass}
        >
          {KINDS.map(([value, label]) => (
            <option key={value} value={value} className="bg-panel text-fg">
              {label}
            </option>
          ))}
        </select>
      </div>
      <div>
        <label htmlFor={`${id}-clearance`} className="text-xs font-medium text-fg-muted">
          Cosa può dire
        </label>
        <select
          id={`${id}-clearance`}
          value={fields.clearance}
          onChange={(e) => set({ clearance: e.target.value as DeviceFields['clearance'] })}
          aria-describedby={`${id}-clearance-help`}
          className={touchFieldClass}
        >
          {CLEARANCES.map(([value, label]) => (
            <option key={value} value={value} className="bg-panel text-fg">
              {label}
            </option>
          ))}
        </select>
        <p id={`${id}-clearance-help`} className="text-xs text-fg-muted mt-1">
          {CLEARANCE_HELP}
        </p>
      </div>
      <ChoiceGroup legend="Cosa riceve" options={INPUTS} chosen={fields.inputs} onChange={(inputs) => set({ inputs })} />
      <ChoiceGroup legend="Come risponde" options={OUTPUTS} chosen={fields.outputs} onChange={(outputs) => set({ outputs })} />

      <div className="flex flex-wrap justify-end gap-2">
        <button type="button" onClick={onCancel} className={touchButtonClass}>
          Annulla
        </button>
        <button type="submit" disabled={busy || !named} className={touchPrimaryClass}>
          {device ? 'Salva' : 'Aggiungi'}
        </button>
      </div>
    </form>
  );
};
