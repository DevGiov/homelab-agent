import React from 'react';
import type { SystemSettings } from '../../../api/settings';
import type { Confirm } from '../../../hooks/useConfirm';
import type { Notify } from '../../../hooks/useFeedback';
import { useSettingsSection } from '../../../hooks/useSettingsSection';
import { Toggle } from '../../Toggle';
import { FieldHead } from '../channels/channelParts';
import { integerProblem } from './integerProblem';
import { SectionCard, SectionField } from './sectionParts';

/** "Metriche e automazioni" (sezione `system`); stessi intervalli del backend. */
export const SystemCard: React.FC<{ notify: Notify; confirm: Confirm }> = ({ notify, confirm }) => {
  const section = useSettingsSection<SystemSettings>('system', notify, confirm);
  const { settings } = section;
  const problem = (key: string, min: number, max: number, zero = false) =>
    section.changed.includes(key) ? integerProblem(section.valueOf(key), min, max, zero) : null;
  const interval = problem('metrics_sample_interval_s', 10, 3600, true);
  const retention = problem('metrics_retention_days', 1, 365);
  const scheduler = settings?.automation_scheduler.value ?? false;

  return (
    <SectionCard
      section={section}
      confirm={confirm}
      title="Metriche e automazioni"
      testId="agent-system"
      resetMessage="Ripristinare metriche e automazioni al .env? Se il .env conserva le metriche per meno giorni, quelle più vecchie saranno cancellate."
      invalid={Boolean(interval || retention)}
    >
      <SectionField
        section={section}
        field="metrics_sample_interval_s"
        label="Controllo dei servizi (secondi)"
        hint="Ogni quanto si controlla che i servizi rispondano, da 10 a 3600. 0 spegne il controllo e la pulizia delle metriche vecchie."
        problem={interval}
        numeric
      />
      {settings && settings.metrics_sample_interval_s.value > 0 && !settings.status.sampler_running && (
        <p className="text-xs text-amber-300">Il controllo dei servizi non è in funzione.</p>
      )}
      <SectionField
        section={section}
        field="metrics_retention_days"
        label="Conservazione delle metriche (giorni)"
        hint="Da 1 a 365. Per quanto restano tempi e stato dei servizi; abbassandolo i più vecchi si cancellano."
        problem={retention}
        numeric
      />

      {settings && (
        <div className="stack-y-1">
          <FieldHead
            label="Automazioni programmate"
            testKey="automation_scheduler"
            source={settings.automation_scheduler.source}
            onReset={() => section.resetField('automation_scheduler')}
            disabled={section.busy}
          />
          <div className="flex items-center gap-2">
            <Toggle
              checked={scheduler}
              onChange={(on) => section.saveNow('automation_scheduler', on, on ? 'Automazioni programmate accese.' : 'Automazioni programmate spente.')}
              disabled={section.busy}
              label="Automazioni programmate"
            />
            <span className="text-xs font-medium text-fg-muted">{scheduler ? 'Accese' : 'Spente'}</span>
          </div>
          <p className="text-xs text-fg-muted">Fa partire le automazioni agli orari impostati.</p>
          {!scheduler && <p className="text-xs text-amber-300">Le automazioni programmate non partono. Quelle avviate a mano o da un webhook funzionano ancora.</p>}
          {scheduler && !settings.status.scheduler_running && <p className="text-xs text-amber-300">Accese, ma lo scheduler non è in funzione.</p>}
        </div>
      )}
    </SectionCard>
  );
};
