import React, { useId, useState } from 'react';
import { Save, Undo2 } from 'lucide-react';
import type { DelegationMode } from '../../../api/chat';
import type { TaskSettings } from '../../../api/settings';
import { inputClass } from '../providers/providerStyles';
import { FieldHead } from '../channels/channelParts';
import { saveButtonClass, secondaryButtonClass } from '../channels/channelStyles';
import type { ApplySection, ResetSection } from './TaskTab';

export const CLOUD_PARALLEL_MIN = 1;
export const CLOUD_PARALLEL_MAX = 8;

const DELEGATION_CHANNELS = [
  { key: 'delegation_web', label: 'Web UI' },
  { key: 'delegation_telegram', label: 'Telegram' },
  { key: 'delegation_other', label: 'Altri canali / voce' },
] as const;

const DELEGATION_OPTIONS: { value: DelegationMode; label: string }[] = [
  { value: 'auto', label: 'Auto: decide il modello' },
  { value: 'always', label: 'Sempre in background' },
  { value: 'never', label: 'Mai: resta nella chat' },
];

interface Props {
  settings: TaskSettings;
  apply: ApplySection;
  reset: ResetSection;
  disabled: boolean;
}

/** I task del nostro ciclo: quando un messaggio diventa un task (per canale) e quanti girano insieme sui provider cloud. */
export const TasksCard: React.FC<Props> = ({ settings, apply, reset, disabled }) => {
  const id = useId();
  const [draft, setDraft] = useState<string | null>(null);
  const text = draft ?? String(settings.cloud_parallel.value);
  const changed = draft !== null && draft.trim() !== String(settings.cloud_parallel.value);
  const n = Number(text.trim());
  const problem =
    changed && !(/^\d+$/.test(text.trim()) && n >= CLOUD_PARALLEL_MIN && n <= CLOUD_PARALLEL_MAX)
      ? `Scrivi un numero intero da ${CLOUD_PARALLEL_MIN} a ${CLOUD_PARALLEL_MAX}.`
      : null;

  const save = async () => {
    if (await apply('tasks', { fields: { cloud_parallel: n } }, 'Impostazioni dei task salvate.')) setDraft(null);
  };

  return (
    <section className="bg-panel/70 border border-border rounded-xl p-3.5 stack-y-3" aria-labelledby={`${id}-title`} data-testid="tasks-card">
      <h3 id={`${id}-title`} className="text-xs font-semibold text-fg">
        Task
      </h3>

      <div className="stack-y-2">
        <h4 className="text-xs font-medium text-fg-muted">Task in background, per canale</h4>
        {DELEGATION_CHANNELS.map(({ key, label }) => (
          <div key={key} className="stack-y-1">
            <FieldHead
              htmlFor={`${id}-${key}`}
              label={label}
              testKey={key}
              source={settings[key].source}
              onReset={() => apply('tasks', { fields: { [key]: null } }, 'Il campo è tornato al valore del .env.')}
              disabled={disabled}
            />
            <select
              id={`${id}-${key}`}
              value={settings[key].value}
              onChange={(e) => apply('tasks', { fields: { [key]: e.target.value as DelegationMode } }, `Task in background (${label}) salvati.`)}
              disabled={disabled}
              className={`${inputClass} cursor-pointer w-full max-w-xs`}
            >
              {DELEGATION_OPTIONS.map(({ value, label: text }) => (
                <option key={value} value={value}>
                  {text}
                </option>
              ))}
            </select>
          </div>
        ))}
        <p className="text-xs text-fg-muted">
          Vale per i messaggi che non scelgono per sé: nella chat, la barra delle opzioni ("In background") vince su questo valore.
          Con Auto, senza risposta del modello la Web UI resta nella chat e gli altri canali vanno in background.
        </p>
      </div>

      <div className="stack-y-1">
        <FieldHead
          htmlFor={`${id}-parallel`}
          label="Task insieme sui provider cloud"
          testKey="cloud_parallel"
          source={settings.cloud_parallel.source}
          onReset={async () => {
            if (await apply('tasks', { fields: { cloud_parallel: null } }, 'Il campo è tornato al valore del .env.')) setDraft(null);
          }}
          disabled={disabled}
        />
        <input
          id={`${id}-parallel`}
          type="number"
          inputMode="numeric"
          min={CLOUD_PARALLEL_MIN}
          max={CLOUD_PARALLEL_MAX}
          value={text}
          onChange={(e) => setDraft(e.target.value)}
          disabled={disabled}
          aria-invalid={problem ? true : undefined}
          className={`${inputClass} font-mono w-24`}
        />
        <p className="text-xs text-fg-muted">
          Da {CLOUD_PARALLEL_MIN} a {CLOUD_PARALLEL_MAX}. Sul provider locale i task vanno uno alla volta.
        </p>
        {problem && (
          <p role="alert" className="text-xs text-rose-300">
            {problem}
          </p>
        )}
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <button type="button" onClick={save} disabled={!changed || !!problem || disabled} aria-label="Salva i task" className={saveButtonClass}>
          <Save size={12} aria-hidden="true" /> Salva
        </button>
        <button
          type="button"
          onClick={async () => {
            if (await reset('tasks')) setDraft(null);
          }}
          disabled={disabled}
          aria-label="Ripristina il .env dei task"
          className={`${secondaryButtonClass} ml-auto`}
        >
          <Undo2 size={12} aria-hidden="true" /> Ripristina il .env
        </button>
      </div>
    </section>
  );
};
