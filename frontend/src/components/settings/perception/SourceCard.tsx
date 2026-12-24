import React, { useId, useState } from 'react';
import { changeSource, type ListeningMode, type PerceptionSource, type SourceChanges } from '../../../api/perception';
import type { Confirm } from '../../../hooks/useConfirm';
import { formatApiError } from '../../../utils/error';
import { relativeTime } from '../../../utils/relativeTime';
import { Toggle } from '../../Toggle';
import { touchFieldClass, touchPrimaryClass, touchToggleClass } from '../touchStyles';
import { HoursFields } from './HoursFields';
import { HALF_HOURS_MESSAGE, joinHours, splitHours, type Hours } from './hours';
import { Thresholds } from './Thresholds';

const MODES: Array<[ListeningMode, string, string]> = [
  ['on_request', 'Solo quando lo chiedo', 'Passa solo ciò che segue il tasto o la parola di attivazione.'],
  ['scheduled', 'A orari', 'Negli orari scelti passa tutto; fuori, solo ciò che chiedi.'],
  ['continuous', 'Sempre', 'Passa tutto ciò che si sente.'],
];

type HoursKey = 'scheduled_hours' | 'quiet_hours';

interface SourceCardProps {
  source: PerceptionSource;
  name: string;
  confirm: Confirm;
  onChanged: (source: PerceptionSource) => void;
}

export const SourceCard: React.FC<SourceCardProps> = ({ source, name, confirm, onChanged }) => {
  const id = useId();
  const [busy, setBusy] = useState(false);
  const [drafts, setDrafts] = useState<Partial<Record<HoursKey, Hours>>>({});
  const [errors, setErrors] = useState<Partial<Record<'main' | HoursKey, string>>>({});

  const save = async (changes: SourceChanges, field: 'main' | HoursKey = 'main') => {
    setBusy(true);
    setErrors((e) => ({ ...e, [field]: undefined }));
    try {
      onChanged(await changeSource(source.source_id, changes));
      return true;
    } catch (err) {
      setErrors((e) => ({ ...e, [field]: formatApiError(err) }));
      return false;
    } finally {
      setBusy(false);
    }
  };

  const chooseMode = async (mode: ListeningMode) => {
    if (
      mode === 'continuous' &&
      !(await confirm({
        message: `Ascoltare sempre con «${name}»? Si raccoglie tutto ciò che si sente, anche le parole di altre persone: chi sta lì dovrebbe saperlo.`,
        confirmLabel: 'Ascolta sempre',
      }))
    )
      return;
    await save({ mode });
  };

  const hours = (key: HoursKey, legend: string, help: string) => {
    const value = drafts[key] ?? splitHours(source[key]);
    const forget = () => setDrafts(({ [key]: _saved, ...rest }) => rest);
    const submit = async () => {
      const joined = joinHours(value);
      if (joined === null) setErrors((e) => ({ ...e, [key]: HALF_HOURS_MESSAGE }));
      else if (await save({ [key]: joined }, key)) forget();
    };
    return (
      <div className="stack-y-2">
        <HoursFields legend={legend} help={help} value={value} error={errors[key]} onChange={(next) => setDrafts((d) => ({ ...d, [key]: next }))} />
        {drafts[key] && joinHours(value) !== source[key] && (
          <button type="button" onClick={submit} disabled={busy} aria-label={`Salva gli orari: ${legend}, ${name}`} className={touchPrimaryClass}>
            Salva gli orari
          </button>
        )}
      </div>
    );
  };

  const seen = source.last_seen ? relativeTime(source.last_seen) : null;

  return (
    <li data-testid={`source-${source.source_id}`} className="rounded-xl border border-border bg-panel/60 p-3 stack-y-3">
      <div className="flex items-start justify-between gap-4">
        <div className="min-w-0 text-xs">
          <p className="font-semibold text-fg [overflow-wrap:anywhere]">{name}</p>
          <p className="text-fg-muted">
            {seen ? `Ultimo invio ${seen}` : 'Non ha ancora mandato niente'}
            {!source.enabled && ' · spenta'}
          </p>
        </div>
        <div className="pt-2 pr-2 shrink-0">
          <Toggle checked={source.enabled} onChange={(enabled) => void save({ enabled })} disabled={busy} label={`Accesa: ${name}`} className={touchToggleClass} />
        </div>
      </div>

      <div className="stack-y-1">
        <label htmlFor={`${id}-mode`} className="text-xs font-semibold text-fg">Quando ascolta</label>
        <select id={`${id}-mode`} value={source.mode} disabled={busy} onChange={(e) => void chooseMode(e.target.value as ListeningMode)} className={touchFieldClass}>
          {MODES.map(([value, label]) => (
            <option key={value} value={value}>{label}</option>
          ))}
        </select>
        <p className="text-xs text-fg-muted">{MODES.find(([value]) => value === source.mode)?.[2]}</p>
        {errors.main && <p role="alert" className="text-xs text-rose-400 [overflow-wrap:anywhere]">{errors.main}</p>}
      </div>

      {source.mode === 'scheduled' &&
        hours('scheduled_hours', 'Orari di ascolto', 'Ora di Roma. Senza orari vale come «Solo quando lo chiedo».')}
      {hours('quiet_hours', 'Orari di silenzio', 'Ora di Roma. In questi orari da qui non si raccoglie niente, nemmeno se lo chiedi.')}

      <Thresholds source={name} thresholds={source.thresholds} busy={busy} onSave={(thresholds) => save({ thresholds })} />
    </li>
  );
};
