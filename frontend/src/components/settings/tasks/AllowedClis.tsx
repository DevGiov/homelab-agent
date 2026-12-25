import React, { useState } from 'react';
import type { ExecutorSettings } from '../../../api/settings';
import { useExecutors } from '../../../hooks/useExecutors';
import { Toggle } from '../../Toggle';
import { FieldHead } from '../channels/channelParts';
import type { ApplySection } from './TaskTab';

const tag = 'px-1.5 py-0.5 rounded-sm text-xs border border-border text-fg-muted';

interface Props {
  settings: ExecutorSettings;
  apply: ApplySection;
  disabled: boolean;
}

/** Un interruttore per ogni CLI del runner. Si salva l'elenco delle spente: una CLI nuova nasce accesa. */
export const AllowedClis: React.FC<Props> = ({ settings, apply, disabled }) => {
  const executors = useExecutors();
  const [error, setError] = useState<string | null>(null);
  const off = settings.disabled_clis.value;
  const clis = executors?.clis ?? [];

  const save = (next: string[] | null) => {
    // Durante un salvataggio si ignora il tocco, senza spegnere il controllo: il focus della tastiera resta lì
    if (disabled) return;
    setError(null);
    void apply('executors', { fields: { disabled_clis: next } }, undefined, setError);
  };

  return (
    <fieldset className="stack-y-1.5 min-w-0" aria-label="Agenti ammessi">
      <FieldHead label="Agenti ammessi" testKey="disabled_clis" source={settings.disabled_clis.source} onReset={() => save(null)} disabled={disabled} />
      {clis.map((cli) => (
        <div key={cli.id} className="flex items-start gap-2 min-w-0">
          <Toggle
            checked={!off.includes(cli.id)}
            onChange={(on) => save(on ? off.filter((id) => id !== cli.id) : [...off.filter((id) => id !== cli.id), cli.id])}
            label={cli.name}
            size="sm"
            className="shrink-0"
          />
          <div className="flex-1 min-w-0 flex flex-wrap items-center gap-x-2 gap-y-1">
            <span className="text-xs text-fg [overflow-wrap:anywhere]">{cli.name}</span>
            {cli.commands && <span className={tag}>esegue comandi</span>}
            {cli.local && <span className={tag}>modello locale</span>}
            {!cli.available && <span className="text-xs text-amber-300">non disponibile sul runner</span>}
          </div>
        </div>
      ))}
      {clis.length === 0 && <p className="text-xs text-fg-muted">{executors ? 'Il runner non ha agenti configurati.' : 'Elenco degli agenti non disponibile.'}</p>}
      {error && (
        <p role="alert" className="text-xs text-rose-300 [overflow-wrap:anywhere]">
          {error}
        </p>
      )}
    </fieldset>
  );
};
