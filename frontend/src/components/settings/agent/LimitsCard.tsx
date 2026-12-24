import React, { useId } from 'react';
import type { AgentSettings, InterleavedThinking } from '../../../api/settings';
import type { Confirm } from '../../../hooks/useConfirm';
import type { Notify } from '../../../hooks/useFeedback';
import { useSettingsSection } from '../../../hooks/useSettingsSection';
import { FieldHead } from '../channels/channelParts';
import { inputClass } from '../providers/providerStyles';
import { integerProblem } from './integerProblem';
import { SectionCard, SectionField } from './sectionParts';

const THINKING: Record<InterleavedThinking, string> = { auto: 'Auto', on: 'Sempre', off: 'Mai' };

/** "Limiti e modelli" (sezione `agent`); stessi intervalli del backend. */
export const LimitsCard: React.FC<{ notify: Notify; confirm: Confirm }> = ({ notify, confirm }) => {
  const id = useId();
  const section = useSettingsSection<AgentSettings>('agent', notify, confirm);
  const changed = (key: string) => section.changed.includes(key);

  const observation = changed('observation_limit') ? integerProblem(section.valueOf('observation_limit'), 500, 50000) : null;
  let truncation = changed('truncation_limit') ? integerProblem(section.valueOf('truncation_limit'), 5000, 400000) : null;
  if (!observation && !truncation && (changed('observation_limit') || changed('truncation_limit')) && Number(section.valueOf('truncation_limit')) < Number(section.valueOf('observation_limit'))) {
    truncation = 'Non può stare sotto il limite di un singolo risultato: alza questo o abbassa l’altro.';
  }
  const url = section.valueOf('watchdog_url').trim();
  const watchdog = changed('watchdog_url') && url !== '' && !/^https?:\/\/[^\s/?#]+\S*$/i.test(url) ? 'Scrivi un indirizzo che inizi con http:// o https://, oppure lascia vuoto.' : null;
  const reachable = section.settings?.status.watchdog_reachable;

  return (
    <SectionCard
      section={section}
      confirm={confirm}
      title="Limiti e modelli"
      testId="agent-limits"
      resetMessage="Ripristinare limiti e modelli al .env? Le modifiche fatte dalla UI vengono tolte."
      invalid={Boolean(observation || truncation || watchdog)}
    >
      <SectionField
        section={section}
        field="observation_limit"
        label="Caratteri riletti di ogni risultato"
        hint="Da 500 a 50000. Di più: l'agente sceglie il passo successivo sapendo di più, ma ogni passo è più lento."
        problem={observation}
        numeric
      />
      <SectionField
        section={section}
        field="truncation_limit"
        label="Caratteri di tutti i risultati per la risposta"
        hint="Da 5000 a 400000. Oltre questo tetto la risposta finale non vede il resto dei risultati."
        problem={truncation}
        numeric
      />

      <div className="stack-y-1 min-w-0">
        <FieldHead
          htmlFor={`${id}-thinking`}
          label="Ragionamento tra i passi"
          testKey="interleaved_thinking"
          source={section.sourceOf('interleaved_thinking')}
          onReset={() => section.resetField('interleaved_thinking')}
          disabled={section.busy}
        />
        <select
          id={`${id}-thinking`}
          value={section.valueOf('interleaved_thinking')}
          onChange={(e) => section.change('interleaved_thinking', e.target.value)}
          disabled={section.busy}
          aria-describedby={`${id}-thinking-hint`}
          className={`${inputClass} max-w-48`}
        >
          {Object.entries(THINKING).map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
        <p id={`${id}-thinking-hint`} className="text-xs text-fg-muted">
          Se il modello rivede cosa aveva pensato nei passi precedenti; «Auto» lo fa solo con i modelli che lo reggono.
        </p>
      </div>

      <SectionField
        section={section}
        field="watchdog_url"
        label="Indirizzo del watchdog"
        hint="Il servizio che dice quali modelli si possono usare ora; vuoto = nessun modello viene bloccato."
        problem={watchdog}
        placeholder="http://watchdog.example.local:8080"
      />
      {typeof reachable === 'boolean' && (
        <p className={`text-xs ${reachable ? 'text-fg-muted' : 'text-amber-300'}`} data-testid="watchdog-status">
          {reachable ? 'Il watchdog risponde.' : 'Il watchdog non risponde: intanto nessun modello viene bloccato.'}
        </p>
      )}
    </SectionCard>
  );
};
