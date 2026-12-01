import React, { useId, useState } from 'react';
import { Save, Undo2 } from 'lucide-react';
import { CLI_NAMES } from '../../../api/executors';
import {
  EXECUTOR_LIMIT_KEYS,
  type ExecutorCli,
  type ExecutorLimitKey,
  type ExecutorSettings,
} from '../../../api/settings';
import { SOURCE_LABELS } from '../../../utils/providerKinds';
import { Toggle } from '../../Toggle';
import { inputClass, labelClass } from '../providers/providerStyles';
import { FieldHead } from '../channels/channelParts';
import { saveButtonClass, secondaryButtonClass, tokenStatus } from '../channels/channelStyles';
import type { ApplySection, ResetSection } from './TaskTab';

const CLIS: ExecutorCli[] = ['claude', 'agy', 'grok'];

/** Nome, intervallo e spiegazione dei quattro limiti (contratto T5a, sezione 2). */
const LIMITS: Record<ExecutorLimitKey, { label: string; min: number; max: number }> = {
  max_parallel_total: { label: 'Lavori insieme in tutto', min: 1, max: 4 },
  max_parallel_per_cli: { label: 'Lavori insieme per agente', min: 1, max: 3 },
  max_jobs_per_day_per_cli: { label: 'Lavori al giorno per agente', min: 1, max: 100 },
  max_minutes_per_job: { label: 'Minuti al massimo per lavoro', min: 5, max: 240 },
};

const limitError = (key: ExecutorLimitKey, text: string): string | null => {
  const { min, max } = LIMITS[key];
  const t = text.trim();
  return /^\d+$/.test(t) && Number(t) >= min && Number(t) <= max ? null : `Scrivi un numero intero da ${min} a ${max}.`;
};

const urlError = (text: string): string | null => {
  const t = text.trim();
  if (t === '') return null;
  return /^https?:\/\/[^/\s]+\/?$/i.test(t) ? null : 'Scrivi un indirizzo che inizi con http:// o https://, senza percorso, oppure lascia vuoto.';
};

const badge = 'px-1.5 py-0.5 rounded-sm text-xs font-medium border flex items-center gap-1';

interface Props {
  settings: ExecutorSettings;
  apply: ApplySection;
  reset: ResetSection;
  disabled: boolean;
}

/** Gli agenti esterni (Claude Code, agy, Grok) che lavorano tramite il runner: interruttori, indirizzo, token in sola scrittura, limiti e stato. */
export const ExecutorsCard: React.FC<Props> = ({ settings, apply, reset, disabled }) => {
  const id = useId();
  const [url, setUrl] = useState<string | null>(null);
  const [token, setToken] = useState('');
  const [limits, setLimits] = useState<Partial<Record<ExecutorLimitKey, string>>>({});
  const runner = settings.status.runner;
  const canStore = settings.can_store_secrets;

  const urlText = url ?? settings.runner_url.value;
  const urlChanged = url !== null && url.trim() !== settings.runner_url.value;
  const urlProblem = urlChanged ? urlError(urlText) : null;
  const changedLimits = EXECUTOR_LIMIT_KEYS.filter((k) => limits[k] !== undefined && limits[k]!.trim() !== String(settings[k].value));
  const limitProblems = Object.fromEntries(changedLimits.map((k) => [k, limitError(k, limits[k]!)])) as Partial<Record<ExecutorLimitKey, string | null>>;
  const anyProblem = !!urlProblem || changedLimits.some((k) => limitProblems[k]);
  const dirty = urlChanged || changedLimits.length > 0 || token !== '';

  const clear = () => {
    setUrl(null);
    setToken('');
    setLimits({});
  };

  const save = async () => {
    const fields: Record<string, string | number> = {};
    if (urlChanged) fields.runner_url = urlText.trim();
    for (const k of changedLimits) fields[k] = Number(limits[k]!.trim());
    const patch: { fields?: typeof fields; secrets?: { runner_token: string } } = {};
    if (Object.keys(fields).length > 0) patch.fields = fields;
    if (token !== '') patch.secrets = { runner_token: token };
    const ok = await apply('executors', patch, 'Agenti esterni salvati.');
    // Il token scritto non resta nel modulo nemmeno dopo un errore: va riscritto (sola scrittura)
    setToken('');
    if (ok) clear();
  };

  const resetField = async (key: string) => {
    if (await apply('executors', { fields: { [key]: null } }, 'Il campo è tornato al valore del .env.')) {
      if (key === 'runner_url') setUrl(null);
      else setLimits((l) => ({ ...l, [key]: undefined }));
    }
  };

  return (
    <section className="bg-panel/70 border border-border rounded-xl p-3.5 stack-y-4" aria-labelledby={`${id}-title`} data-testid="executors-card">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
        <h3 id={`${id}-title`} className="text-xs font-semibold text-fg">
          Agenti esterni
        </h3>
        <span
          data-testid="runner-status"
          className={`${badge} ${runner.reachable ? 'bg-emerald-500/10 text-emerald-300 border-emerald-500/25' : 'bg-amber-500/10 text-amber-300 border-amber-500/25'}`}
        >
          {runner.reachable ? 'runner raggiungibile' : 'runner non raggiungibile'}
        </span>
      </div>
      <p className="text-xs text-fg-muted leading-relaxed">
        Claude Code, agy e Grok lavorano sulla macchina del workspace, con i tuoi abbonamenti, tramite il runner. Ogni lavoro crea un ramo da rivedere.
      </p>

      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <Toggle
          checked={settings.enabled.value}
          onChange={(enabled) => apply('executors', { fields: { enabled } }, enabled ? 'Agenti esterni attivati.' : 'Agenti esterni disattivati.')}
          disabled={disabled}
          label="Agenti esterni attivi"
          size="sm"
        />
        <span className="text-xs font-medium text-fg-muted">{settings.enabled.value ? 'Accesi' : 'Spenti'}</span>
        <span className="text-xs text-fg-muted" data-testid="origin-executors-enabled">
          ({SOURCE_LABELS[settings.enabled.source]})
        </span>
        {settings.enabled.source === 'ui' && (
          <button
            type="button"
            onClick={() => resetField('enabled')}
            disabled={disabled}
            aria-label="torna al .env: «Agenti esterni attivi»"
            className="px-1.5 py-0.5 rounded-md text-xs text-accent-text hover:bg-accent/10 cursor-pointer disabled:opacity-40"
          >
            torna al .env
          </button>
        )}
      </div>

      <div className="stack-y-1">
        <FieldHead
          htmlFor={`${id}-url`}
          label="Indirizzo del runner"
          testKey="runner_url"
          source={settings.runner_url.source}
          onReset={() => resetField('runner_url')}
          disabled={disabled}
        />
        <input
          id={`${id}-url`}
          type="text"
          inputMode="url"
          value={urlText}
          onChange={(e) => setUrl(e.target.value)}
          disabled={disabled}
          placeholder="http://macchina:8765"
          aria-invalid={urlProblem ? true : undefined}
          className={`${inputClass} font-mono`}
        />
        {urlProblem && (
          <p role="alert" className="text-xs text-rose-300">
            {urlProblem}
          </p>
        )}
      </div>

      <div className="stack-y-1" role="group" aria-label="Credenziale del runner">
        <label htmlFor={`${id}-token`} className={labelClass}>
          Token del runner
        </label>
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <span className="text-xs text-fg-muted" data-testid="secret-runner_token">
            {tokenStatus(settings.secrets.runner_token)}
          </span>
          {settings.secrets.runner_token.source === 'ui' && (
            <button
              type="button"
              onClick={() => apply('executors', { secrets: { runner_token: null } }, 'Token tolto dalla UI.')}
              disabled={disabled}
              aria-label="Togli il token del runner salvato dalla UI"
              className="px-1.5 py-0.5 rounded-md text-xs text-accent-text hover:bg-accent/10 cursor-pointer disabled:opacity-40"
            >
              Togli
            </button>
          )}
        </div>
        {!canStore && (
          <p id={`${id}-reason`} className="text-xs text-amber-300">
            Il token non si può salvare dalla UI: imposta API_SECRET_KEY nel .env e ricrea il backend.
          </p>
        )}
        <input
          id={`${id}-token`}
          type="password"
          autoComplete="new-password"
          value={token}
          onChange={(e) => setToken(e.target.value)}
          disabled={disabled || !canStore}
          aria-describedby={canStore ? undefined : `${id}-reason`}
          placeholder={canStore ? 'Scrivi il nuovo token (sola scrittura, almeno 16 caratteri)' : 'imposta API_SECRET_KEY nel .env'}
          className={`${inputClass} font-mono`}
        />
      </div>

      <fieldset className="stack-y-1.5 min-w-0">
        <legend className={labelClass}>Agenti ammessi</legend>
        {CLIS.map((cli) => (
          <div key={cli} className="flex flex-wrap items-center gap-x-2 gap-y-1">
            <Toggle
              checked={settings[cli].value}
              onChange={(value) => apply('executors', { fields: { [cli]: value } })}
              disabled={disabled}
              label={CLI_NAMES[cli]}
              size="sm"
            />
            <span className="text-xs text-fg">{CLI_NAMES[cli]}</span>
            {runner.clis && runner.reachable && !runner.clis.includes(cli) && <span className="text-xs text-amber-300">non configurato sul runner</span>}
          </div>
        ))}
      </fieldset>

      <div className="grid gap-3 sm:grid-cols-2">
        {EXECUTOR_LIMIT_KEYS.map((key) => {
          const { label, min, max } = LIMITS[key];
          const shown = limits[key] ?? String(settings[key].value);
          const problem = changedLimits.includes(key) ? limitProblems[key] : null;
          const cap = runner.limits?.[key];
          return (
            <div key={key} className="stack-y-1 min-w-0">
              <FieldHead htmlFor={`${id}-${key}`} label={label} testKey={key} source={settings[key].source} onReset={() => resetField(key)} disabled={disabled} />
              <input
                id={`${id}-${key}`}
                type="number"
                inputMode="numeric"
                min={min}
                max={max}
                value={shown}
                onChange={(e) => setLimits((l) => ({ ...l, [key]: e.target.value }))}
                disabled={disabled}
                aria-invalid={problem ? true : undefined}
                className={`${inputClass} font-mono w-24`}
              />
              <p className="text-xs text-fg-muted">
                Da {min} a {max}.{cap !== undefined && <span data-testid={`cap-${key}`}> Tetto del runner: {cap}.</span>}
              </p>
              {problem && (
                <p role="alert" className="text-xs text-rose-300">
                  {problem}
                </p>
              )}
            </div>
          );
        })}
      </div>

      <div className="stack-y-1 text-xs text-fg-muted" data-testid="runner-details">
        <p className="font-medium text-fg">Stato del runner</p>
        <p>{runner.reachable ? 'Raggiungibile.' : `Non raggiungibile${runner.error ? `: ${runner.error}` : '.'}`}</p>
        {runner.reachable && (
          <>
            <p>Agenti disponibili: {runner.clis && runner.clis.length > 0 ? runner.clis.map((c) => (CLI_NAMES as Record<string, string>)[c] ?? c).join(', ') : 'nessuno'}.</p>
            {runner.jobs_today && Object.keys(runner.jobs_today).length > 0 && (
              <p>Lavori di oggi: {Object.entries(runner.jobs_today).map(([c, n]) => `${(CLI_NAMES as Record<string, string>)[c] ?? c} ${n}`).join(', ')}.</p>
            )}
          </>
        )}
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <button type="button" onClick={save} disabled={!dirty || anyProblem || disabled} aria-label="Salva gli agenti esterni" className={saveButtonClass}>
          <Save size={12} aria-hidden="true" /> Salva
        </button>
        {dirty && <span className="text-xs text-fg-muted">Ci sono modifiche non salvate.</span>}
        <button
          type="button"
          onClick={async () => {
            if (await reset('executors')) clear();
          }}
          disabled={disabled}
          aria-label="Ripristina il .env degli agenti esterni"
          className={`${secondaryButtonClass} ml-auto`}
        >
          <Undo2 size={12} aria-hidden="true" /> Ripristina il .env
        </button>
      </div>
    </section>
  );
};
