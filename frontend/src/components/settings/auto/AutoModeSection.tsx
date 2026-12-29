import React, { useCallback, useEffect, useId, useState } from 'react';
import { Bot, Loader2, Lock, RefreshCw, Save, Undo2 } from 'lucide-react';
import { getSection, patchSection, resetSection } from '../../../api/settings';
import {
  AUTO_NUMBER_KEYS,
  AUTO_PHASE_SHADOW,
  AUTO_RULES_MAX,
  type AutoClassMode,
  type AutoModeSettings,
  type AutoModeSettingsPatch,
  type AutoNumberKey,
  type AutoPhase,
  type AutoTrialState,
} from '../../../api/security';
import { useConfirm } from '../../../hooks/useConfirm';
import { useFeedback } from '../../../hooks/useFeedback';
import { formatApiError } from '../../../utils/error';
import { settingsErrorMessage } from '../../../utils/settingsErrors';
import { ConfirmDialog } from '../../ConfirmDialog';
import { Toggle } from '../../Toggle';
import { FieldHead } from '../channels/channelParts';
import { saveButtonClass, secondaryButtonClass } from '../channels/channelStyles';
import { inputClass } from '../providers/providerStyles';
import { AutoDecisionsSection } from './AutoDecisionsSection';
import { classCatalogue, effectiveClassMode } from './autoClasses';

const PHASES: Array<{ value: AutoPhase; label: string; description: string }> = [
  {
    value: AUTO_PHASE_SHADOW,
    label: 'Ombra',
    description: 'Il revisore valuta ogni richiesta e registra cosa farebbe, ma le conferme le decidi ancora tu. Serve a verificare che sia affidabile.',
  },
  {
    value: 'on',
    label: 'Attiva',
    description: 'Il revisore approva da solo ciò che hai chiesto. Se rifiuta o ha un dubbio, la richiesta arriva a te con il motivo.',
  },
];

const TRIAL_STATES: Array<{ value: AutoTrialState; label: string }> = [
  { value: 'off', label: 'Spenta' },
  { value: AUTO_PHASE_SHADOW, label: 'In prova' },
  { value: 'on', label: 'Attiva' },
];

/** Nome, intervallo e spiegazione dei quattro numeri (il backend ha l'ultima parola e risponde con l'errore). */
const NUMBERS: Record<AutoNumberKey, { label: string; min: number; max: number; hint: string }> = {
  max_auto_per_turn: { label: 'Approvazioni automatiche per turno', min: 0, max: 100, hint: 'Oltre questo numero, in un turno la richiesta passa a te.' },
  max_auto_per_run: { label: 'Approvazioni automatiche per task o run', min: 0, max: 500, hint: 'Lo stesso limite per un task o una run di automazione.' },
  denials_before_asking: { label: 'Rifiuti prima di saltare il revisore', min: 1, max: 20, hint: 'Dopo questi rifiuti nello stesso turno o run, le richieste successive arrivano a te senza passare dal revisore.' },
  timeout_s: { label: 'Tempo massimo del revisore (secondi)', min: 1, max: 300, hint: 'Se il revisore non risponde in tempo, la richiesta passa a te.' },
};

const numberError = (key: AutoNumberKey, text: string): string | null => {
  const { min, max } = NUMBERS[key];
  const t = text.trim();
  const n = Number(t);
  return t !== '' && Number.isInteger(n) && n >= min && n <= max ? null : `Scrivi un numero intero da ${min} a ${max}.`;
};

interface Draft {
  phase?: AutoPhase;
  classes?: Record<string, AutoClassMode>;
  rules?: string;
  trials?: Record<string, AutoTrialState>;
  numbers: Partial<Record<AutoNumberKey, string>>;
}

const EMPTY_DRAFT: Draft = { numbers: {} };

/** Blocco "Modalità Auto" di Impostazioni > Sicurezza: fase, classi di azione, regole dell'utente, limiti e decisioni del revisore. */
export const AutoModeSection: React.FC = () => {
  const id = useId();
  const [settings, setSettings] = useState<AutoModeSettings | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [draft, setDraft] = useState<Draft>(EMPTY_DRAFT);
  const { feedback, notify } = useFeedback();
  const { confirm, dialog } = useConfirm();

  const load = useCallback(async () => {
    try {
      setSettings(await getSection<AutoModeSettings>('auto_mode'));
    } catch (err) {
      notify('error', `Impostazioni della modalità Auto non caricate: ${formatApiError(err)}`);
    }
    setLoading(false);
  }, [notify]);

  useEffect(() => {
    load();
  }, [load]);

  const catalogue = settings ? classCatalogue(settings) : [];
  const phase = draft.phase ?? settings?.phase?.value ?? AUTO_PHASE_SHADOW;
  const rules = draft.rules ?? settings?.rules?.value ?? '';
  const savedClasses = settings?.classes?.value;
  const modeOf = (classId: string): AutoClassMode => {
    const info = catalogue.find((c) => c.id === classId)!;
    return effectiveClassMode(info, { ...savedClasses, ...draft.classes });
  };

  const changedNumbers = settings ? AUTO_NUMBER_KEYS.filter((k) => draft.numbers[k] !== undefined && draft.numbers[k]!.trim() !== String(settings[k]?.value)) : [];
  const problems = Object.fromEntries(changedNumbers.map((k) => [k, numberError(k, draft.numbers[k]!)])) as Partial<Record<AutoNumberKey, string | null>>;
  const anyProblem = changedNumbers.some((k) => problems[k]);
  const changedClasses = catalogue.filter((c) => !c.locked && draft.classes?.[c.id] !== undefined && draft.classes[c.id] !== effectiveClassMode(c, savedClasses));
  const phaseChanged = draft.phase !== undefined && draft.phase !== settings?.phase?.value;
  const rulesChanged = draft.rules !== undefined && draft.rules !== (settings?.rules?.value ?? '');
  const trialOf = (trialId: string): AutoTrialState => draft.trials?.[trialId] ?? settings?.trials.value[trialId] ?? AUTO_PHASE_SHADOW;
  const trialsChanged = Object.entries(draft.trials ?? {}).some(([k, v]) => v !== settings?.trials.value[k]);
  const dirty = trialsChanged || phaseChanged || rulesChanged || changedClasses.length > 0 || changedNumbers.length > 0;

  /** Salva una modifica; `false` se la chiamata è fallita (l'errore è già mostrato). */
  const apply = async (patch: AutoModeSettingsPatch, success?: string): Promise<boolean> => {
    setBusy(true);
    try {
      setSettings(await patchSection<AutoModeSettings>('auto_mode', patch));
      if (success) notify('success', success);
      return true;
    } catch (err) {
      notify('error', settingsErrorMessage(err));
      return false;
    } finally {
      setBusy(false);
    }
  };

  const save = async () => {
    if (!settings) return;
    const fields: NonNullable<AutoModeSettingsPatch['fields']> = {};
    if (phaseChanged) fields.phase = draft.phase;
    if (rulesChanged) fields.rules = draft.rules;
    if (trialsChanged) fields.trials = { ...settings.trials.value, ...draft.trials };
    if (changedClasses.length > 0) {
      // Tutte le classi modificabili: il backend può sostituire la mappa invece di unirla
      fields.classes = Object.fromEntries(catalogue.filter((c) => !c.locked).map((c) => [c.id, modeOf(c.id)]));
    }
    for (const k of changedNumbers) fields[k] = Number(draft.numbers[k]!.trim());
    if (await apply({ fields }, 'Modalità Auto salvata.')) setDraft(EMPTY_DRAFT);
  };

  const resetField = async (field: keyof NonNullable<AutoModeSettingsPatch['fields']>) => {
    if (await apply({ fields: { [field]: null } }, 'Il campo è tornato al valore predefinito.')) {
      setDraft((d) => (field === 'phase' || field === 'classes' || field === 'rules' || field === 'trials' ? { ...d, [field]: undefined } : { ...d, numbers: { ...d.numbers, [field]: undefined } }));
    }
  };

  const resetAll = async () => {
    const confirmed = await confirm({
      message: 'Ripristinare la modalità Auto ai valori predefiniti? Fase, classi, regole e limiti salvati dalla UI vengono tolti.',
      confirmLabel: 'Ripristina',
    });
    if (!confirmed) return;
    setBusy(true);
    try {
      setSettings(await resetSection<AutoModeSettings>('auto_mode'));
      setDraft(EMPTY_DRAFT);
      notify('success', 'Modalità Auto ripristinata ai valori predefiniti.');
    } catch (err) {
      notify('error', settingsErrorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="stack-y-3" data-testid="auto-mode">
      <ConfirmDialog {...dialog} />
      <section className="bg-panel/70 border border-border rounded-xl p-3.5 stack-y-4" aria-labelledby={`${id}-title`}>
        <div className="flex flex-wrap items-start justify-between gap-x-2 gap-y-1">
          <div className="flex items-center gap-2">
            <Bot size={15} className="text-accent-text" aria-hidden="true" />
            <h3 id={`${id}-title`} className="text-xs font-semibold text-fg">
              Modalità Auto
            </h3>
          </div>
          <button
            type="button"
            onClick={() => {
              setLoading(true);
              load();
            }}
            disabled={loading}
            aria-label="Ricarica le impostazioni della modalità Auto"
            className="p-1 shrink-0 text-fg-muted hover:text-fg transition rounded-sm cursor-pointer"
            title="Ricarica"
          >
            <RefreshCw size={12} className={loading ? 'animate-spin' : ''} aria-hidden="true" />
          </button>
        </div>
        <p className="text-xs text-fg-muted leading-relaxed">
          Con la modalità di sicurezza <strong>Auto</strong> un revisore (lo stesso modello della chat) guarda le richieste di conferma prima di te: approva ciò che hai chiesto, e ti passa il resto con il motivo. I blocchi
          deterministici di livello 1 restano sempre attivi, e il revisore non vede i risultati dei tool né il contenuto del web. Le modifiche valgono subito.
        </p>

        {feedback && (
          <div
            role={feedback.type === 'error' ? 'alert' : 'status'}
            className={`p-2 rounded-lg text-xs border break-words ${
              feedback.type === 'success' ? 'bg-emerald-950/40 border-emerald-800/60 text-emerald-300' : 'bg-rose-950/40 border-rose-800/60 text-rose-300'
            }`}
          >
            {feedback.text}
          </div>
        )}

        {loading && !settings && (
          <p className="flex items-center gap-2 text-xs text-fg-muted">
            <Loader2 size={13} className="animate-spin" aria-hidden="true" /> Caricamento...
          </p>
        )}

        {settings && (
          <>
            <div className="stack-y-1.5" role="radiogroup" aria-label="Fase del revisore">
              <FieldHead label="Fase" testKey="phase" source={settings.phase?.source ?? 'default'} onReset={() => resetField('phase')} disabled={busy} />
              <div className="grid gap-2 sm:grid-cols-2">
                {PHASES.map((p) => (
                  <label
                    key={p.value}
                    className={`flex items-start gap-2 rounded-xl border p-2.5 cursor-pointer transition ${
                      phase === p.value ? 'bg-accent/15 border-accent ring-1 ring-accent/40' : 'bg-bg/60 border-border hover:border-accent/30'
                    }`}
                  >
                    <input
                      type="radio"
                      name={`${id}-phase-radio`}
                      value={p.value}
                      checked={phase === p.value}
                      onChange={() => setDraft((d) => ({ ...d, phase: p.value }))}
                      disabled={busy}
                      className="mt-0.5"
                    />
                    <span className="min-w-0">
                      <span className="block text-xs font-semibold text-fg">{p.label}</span>
                      <span className="block text-xs text-fg-muted leading-snug">{p.description}</span>
                    </span>
                  </label>
                ))}
              </div>
            </div>

            <div className="stack-y-1.5">
              <FieldHead label="Classi di azione" testKey="classes" source={settings.classes?.source ?? 'default'} onReset={() => resetField('classes')} disabled={busy} />
              <p className="text-xs text-fg-muted">
                <strong>Auto</strong>: il revisore può approvare da solo. <strong>Chiede</strong>: decidi sempre tu, con il parere del revisore. Le classi bloccate chiedono
                sempre e non si cambiano.
              </p>
              {catalogue.length === 0 ? (
                <p className="text-xs text-fg-muted italic">Il backend non ha elencato classi di azione.</p>
              ) : (
                <ul aria-label="Classi di azione" className="stack-y-1" data-testid="auto-classes">
                  {catalogue.map((c) => {
                    const mode = modeOf(c.id);
                    return (
                      <li
                        key={c.id}
                        data-testid={`class-${c.id}`}
                        className="flex items-start justify-between gap-3 rounded-lg border border-border/60 bg-bg/40 px-2.5 py-1.5"
                      >
                        <div className="min-w-0">
                          <div className="text-xs font-medium text-fg">{c.label || c.id}</div>
                          {c.description && <div className="text-xs text-fg-muted leading-snug">{c.description}</div>}
                        </div>
                        {c.locked ? (
                          <span
                            className="flex items-center gap-1 shrink-0 px-1.5 py-0.5 rounded-md border border-rose-500/30 bg-rose-500/10 text-xs text-rose-300"
                            title="Chiede sempre a te: non si può cambiare"
                            data-testid={`locked-${c.id}`}
                          >
                            <Lock size={11} aria-hidden="true" /> Bloccata
                          </span>
                        ) : (
                          <div className="flex items-center gap-2 shrink-0">
                            <span className="text-xs text-fg-muted w-14 text-right" aria-hidden="true">
                              {mode === 'auto' ? 'Auto' : 'Chiede'}
                            </span>
                            <Toggle
                              checked={mode === 'auto'}
                              onChange={(on) => setDraft((d) => ({ ...d, classes: { ...d.classes, [c.id]: on ? 'auto' : 'ask' } }))}
                              disabled={busy}
                              label={`${c.label || c.id}: il revisore può approvare`}
                              size="sm"
                            />
                          </div>
                        )}
                      </li>
                    );
                  })}
                </ul>
              )}
            </div>

            <div className="stack-y-1.5">
              <FieldHead label="Regole in prova" testKey="trials" source={settings.trials.source} onReset={() => resetField('trials')} disabled={busy} />
              <p className="text-xs text-fg-muted">
                Due casi in cui la conferma si può evitare. <strong>In prova</strong>: non cambia niente, si conta soltanto cosa avrebbero fatto; il conto è sotto, in «Decisioni del revisore».
              </p>
              <ul aria-label="Regole in prova" className="stack-y-1">
                {(settings.status?.trials ?? []).map((t) => (
                  <li key={t.id} className="flex flex-wrap items-start justify-between gap-x-3 gap-y-1.5 rounded-lg border border-border/60 bg-bg/40 px-2.5 py-1.5">
                    <div className="min-w-0 basis-60 grow">
                      <label htmlFor={`${id}-trial-${t.id}`} className="block text-xs font-medium text-fg">
                        {t.label}
                      </label>
                      <div className="text-xs text-fg-muted leading-snug">{t.description}</div>
                    </div>
                    <select
                      id={`${id}-trial-${t.id}`}
                      value={trialOf(t.id)}
                      onChange={(e) => setDraft((d) => ({ ...d, trials: { ...d.trials, [t.id]: e.target.value as AutoTrialState } }))}
                      disabled={busy}
                      className="shrink-0 bg-bg/60 border border-border rounded-md px-1.5 py-0.5 text-xs text-fg cursor-pointer"
                    >
                      {TRIAL_STATES.map((s) => (
                        <option key={s.value} value={s.value} className="bg-panel text-fg">
                          {s.label}
                        </option>
                      ))}
                    </select>
                  </li>
                ))}
              </ul>
            </div>

            <div className="stack-y-1">
              <FieldHead htmlFor={`${id}-rules`} label="Le tue regole" testKey="rules" source={settings.rules?.source ?? 'default'} onReset={() => resetField('rules')} disabled={busy} />
              <textarea
                id={`${id}-rules`}
                value={rules}
                maxLength={AUTO_RULES_MAX}
                rows={5}
                onChange={(e) => setDraft((d) => ({ ...d, rules: e.target.value }))}
                disabled={busy}
                aria-describedby={`${id}-rules-hint`}
                placeholder="Es. Non approvare mai richieste verso host che non ho nominato. Le scritture sul calendario vanno bene solo se le ho chieste io."
                className={`${inputClass} resize-y`}
              />
              <div id={`${id}-rules-hint`} className="flex flex-wrap justify-between gap-x-2 text-xs text-fg-muted">
                <span>Il revisore le applica come criteri alla chiamata, in linguaggio naturale. Non scavalcano mai i limiti fissi.</span>
                <span className="tabular-nums" data-testid="rules-counter">
                  {rules.length}/{AUTO_RULES_MAX}
                </span>
              </div>
            </div>

            <div className="grid gap-3 sm:grid-cols-2">
              {AUTO_NUMBER_KEYS.map((field) => {
                const { label, min, max, hint } = NUMBERS[field];
                const shown = draft.numbers[field] ?? String(settings[field]?.value ?? '');
                const problem = changedNumbers.includes(field) ? problems[field] : null;
                return (
                  <div key={field} className="stack-y-1 min-w-0">
                    <FieldHead
                      htmlFor={`${id}-${field}`}
                      label={label}
                      testKey={field}
                      source={settings[field]?.source ?? 'default'}
                      onReset={() => resetField(field)}
                      disabled={busy}
                    />
                    <input
                      id={`${id}-${field}`}
                      type="text"
                      inputMode="numeric"
                      value={shown}
                      onChange={(e) => setDraft((d) => ({ ...d, numbers: { ...d.numbers, [field]: e.target.value } }))}
                      disabled={busy}
                      aria-invalid={problem ? true : undefined}
                      className={`${inputClass} font-mono w-24`}
                    />
                    <p className="text-xs text-fg-muted">
                      Da {min} a {max}. {hint}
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

            <div className="flex flex-wrap items-center gap-2">
              <button type="button" onClick={save} disabled={!dirty || anyProblem || busy} aria-label="Salva la modalità Auto" className={saveButtonClass}>
                <Save size={12} aria-hidden="true" /> Salva
              </button>
              {dirty && <span className="text-xs text-fg-muted">Ci sono modifiche non salvate.</span>}
              <button type="button" onClick={resetAll} disabled={busy} aria-label="Ripristina i valori predefiniti della modalità Auto" className={`${secondaryButtonClass} ml-auto`}>
                <Undo2 size={12} aria-hidden="true" /> Ripristina i predefiniti
              </button>
            </div>
          </>
        )}
      </section>

      <AutoDecisionsSection classes={catalogue} trials={settings?.status?.trials} />
    </div>
  );
};

