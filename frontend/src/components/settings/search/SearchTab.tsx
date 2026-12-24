import React, { useCallback, useEffect, useId, useState } from 'react';
import { Loader2, RefreshCw, Save, Undo2 } from 'lucide-react';
import { getSection, patchSection, resetSection, SEARCH_NUMBER_KEYS, type SearchNumberKey, type SearchSettings } from '../../../api/settings';
import { useConfirm } from '../../../hooks/useConfirm';
import { useFeedback } from '../../../hooks/useFeedback';
import { confirmedPatch } from '../../../utils/confirmedPatch';
import { formatApiError } from '../../../utils/error';
import { SOURCE_LABELS } from '../../../utils/providerKinds';
import { settingsErrorMessage } from '../../../utils/settingsErrors';
import { ConfirmDialog } from '../../ConfirmDialog';
import { Toggle } from '../../Toggle';
import { FieldHead } from '../channels/channelParts';
import { saveButtonClass, secondaryButtonClass, tokenStatus } from '../channels/channelStyles';
import { inputClass, labelClass } from '../providers/providerStyles';
import { SearxngCard } from './SearxngCard';

/** Nome, intervallo, unità e spiegazione dei tre numeri della sezione `search` (stessi limiti del backend). */
const NUMBERS: Record<SearchNumberKey, { label: string; min: number; max: number; hint: string }> = {
  monthly_budget_usd: { label: 'Budget mensile (dollari)', min: 0, max: 1000, hint: 'Superato questo importo, Brave viene saltato fino al mese dopo. 0 = mai usato.' },
  price_per_1000_usd: { label: 'Prezzo per 1.000 richieste (dollari)', min: 0, max: 100, hint: 'Serve a stimare la spesa: il prezzo vero è quello del tuo piano Brave.' },
  max_requests_per_second: { label: 'Richieste al secondo al massimo', min: 0.1, max: 50, hint: 'Le ricerche in più aspettano il loro turno.' },
};

const numberError = (key: SearchNumberKey, text: string): string | null => {
  const { min, max } = NUMBERS[key];
  const t = text.trim().replace(',', '.');
  const n = Number(t);
  return t !== '' && Number.isFinite(n) && n >= min && n <= max ? null : `Scrivi un numero da ${min} a ${max}.`;
};

const money = (n: number) => `$${n.toFixed(2)}`;

/** Scheda "Ricerca web": Brave Search API (interruttore, chiave in sola scrittura, budget, prezzo, velocità) con il consumo
 * del mese, e SearXNG. */
export const SearchTab: React.FC = () => {
  const id = useId();
  const [settings, setSettings] = useState<SearchSettings | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [key, setKey] = useState('');
  const [numbers, setNumbers] = useState<Partial<Record<SearchNumberKey, string>>>({});
  const [resets, setResets] = useState(0); // un ripristino butta anche le bozze di SearXNG
  const { feedback, notify } = useFeedback();
  const { confirm, dialog } = useConfirm();

  const load = useCallback(async () => {
    try {
      setSettings(await getSection<SearchSettings>('search'));
    } catch (err) {
      notify('error', `Impostazioni della ricerca non caricate: ${formatApiError(err)}`);
    }
    setLoading(false);
  }, [notify]);

  useEffect(() => {
    load();
  }, [load]);

  /** Salva una modifica, chiedendo conferma se il backend la vuole; `false` se l'utente annulla o la chiamata è fallita
   * (l'errore è già mostrato). */
  const apply = async (patch: object, success?: string): Promise<boolean> => {
    setBusy(true);
    try {
      const next = await confirmedPatch((confirmed) => patchSection<SearchSettings>('search', confirmed ? { ...patch, confirm: true } : patch), confirm);
      if (next === null) return false;
      setSettings(next);
      if (success) notify('success', success);
      return true;
    } catch (err) {
      notify('error', settingsErrorMessage(err));
      return false;
    } finally {
      setBusy(false);
    }
  };

  const changed = settings ? SEARCH_NUMBER_KEYS.filter((k) => numbers[k] !== undefined && numbers[k]!.trim() !== String(settings[k].value)) : [];
  const problems = Object.fromEntries(changed.map((k) => [k, numberError(k, numbers[k]!)])) as Partial<Record<SearchNumberKey, string | null>>;
  const anyProblem = changed.some((k) => problems[k]);
  const dirty = changed.length > 0 || key !== '';

  const save = async () => {
    const fields: Record<string, number> = {};
    for (const k of changed) fields[k] = Number(numbers[k]!.trim().replace(',', '.'));
    const patch: { fields?: typeof fields; secrets?: { brave_api_key: string } } = {};
    if (changed.length > 0) patch.fields = fields;
    if (key !== '') patch.secrets = { brave_api_key: key };
    const ok = await apply(patch, 'Ricerca web salvata.');
    // La chiave scritta non resta nel modulo nemmeno dopo un errore: va riscritta (sola scrittura)
    setKey('');
    if (ok) setNumbers({});
  };

  const resetField = async (field: string) => {
    if (await apply({ fields: { [field]: null } }, 'Il campo è tornato al valore del .env.')) setNumbers((n) => ({ ...n, [field]: undefined }));
  };

  const resetAll = async () => {
    const confirmed = await confirm({
      message: 'Ripristinare la ricerca web al .env? Le modifiche fatte dalla UI (SearXNG e chiave di Brave compresi) vengono tolte.',
      confirmLabel: 'Ripristina',
    });
    if (!confirmed) return;
    setBusy(true);
    try {
      setSettings(await resetSection<SearchSettings>('search'));
      setKey('');
      setNumbers({});
      setResets((n) => n + 1);
      notify('success', 'Impostazioni ripristinate al .env.');
    } catch (err) {
      notify('error', settingsErrorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  const canStore = settings?.can_store_secrets ?? false;
  const usage = settings?.status.usage;

  return (
    <div className="stack-y-3">
      <ConfirmDialog {...dialog} />
      <div className="flex items-start justify-between gap-3">
        <p className="text-xs text-fg-muted leading-relaxed min-w-0">
          La ricerca web prova prima Brave (a pagamento, se attivo e dentro il budget), poi SearXNG e gli altri motori. I valori vengono dal <code>.env</code> finché non li cambi qui. La chiave si scrive e non si rilegge.
          Le modifiche valgono subito.
        </p>
        <button
          type="button"
          onClick={() => {
            setLoading(true);
            load();
          }}
          disabled={loading}
          aria-label="Ricarica le impostazioni della ricerca"
          className="p-1.5 rounded-lg border border-border text-fg-muted hover:text-fg hover:bg-panel-hover shrink-0 cursor-pointer"
          title="Ricarica"
        >
          <RefreshCw size={13} className={loading ? 'animate-spin' : ''} aria-hidden="true" />
        </button>
      </div>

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

      {settings && usage && (
        <section className="bg-panel/70 border border-border rounded-xl p-3.5 stack-y-4" aria-labelledby={`${id}-title`} data-testid="search-card">
          <h3 id={`${id}-title`} className="text-xs font-semibold text-fg">
            Brave Search
          </h3>

          <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
            <Toggle
              checked={settings.enabled.value}
              onChange={(enabled) => apply({ fields: { enabled } }, enabled ? 'Brave attivato.' : 'Brave disattivato.')}
              disabled={busy}
              label="Brave attivo"
              size="sm"
            />
            <span className="text-xs font-medium text-fg-muted">{settings.enabled.value ? 'Acceso' : 'Spento'}</span>
            <span className="text-xs text-fg-muted" data-testid="origin-enabled">
              ({SOURCE_LABELS[settings.enabled.source]})
            </span>
            {settings.enabled.source === 'ui' && (
              <button
                type="button"
                onClick={() => resetField('enabled')}
                disabled={busy}
                aria-label="torna al .env: «Brave attivo»"
                className="px-1.5 py-0.5 rounded-md text-xs text-accent-text hover:bg-accent/10 cursor-pointer disabled:opacity-40"
              >
                torna al .env
              </button>
            )}
          </div>
          {settings.enabled.value && !settings.secrets.brave_api_key.set && <p className="text-xs text-amber-300">Acceso, ma senza chiave: Brave non viene usato.</p>}

          <div className="stack-y-1 text-xs" data-testid="brave-usage">
            <p className="text-fg">
              Questo mese: {usage.requests} {usage.requests === 1 ? 'richiesta' : 'richieste'}, {money(usage.spend_usd)} di {money(usage.budget_usd)}
            </p>
            {usage.exhausted && <p className="text-amber-300">Budget esaurito: Brave viene saltato fino al primo del mese (UTC).</p>}
            {settings.status.problem && <p className="text-amber-300">{settings.status.problem}</p>}
          </div>

          <div className="stack-y-1" role="group" aria-label="Credenziale di Brave">
            <label htmlFor={`${id}-key`} className={labelClass}>
              Chiave API di Brave
            </label>
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
              <span className="text-xs text-fg-muted" data-testid="secret-brave_api_key">
                {tokenStatus(settings.secrets.brave_api_key)}
              </span>
              {settings.secrets.brave_api_key.source === 'ui' && (
                <button
                  type="button"
                  onClick={() => apply({ secrets: { brave_api_key: null } }, 'Chiave tolta dalla UI.')}
                  disabled={busy}
                  aria-label="Togli la chiave di Brave salvata dalla UI"
                  className="px-1.5 py-0.5 rounded-md text-xs text-accent-text hover:bg-accent/10 cursor-pointer disabled:opacity-40"
                >
                  Togli
                </button>
              )}
            </div>
            {!canStore && (
              <p id={`${id}-reason`} className="text-xs text-amber-300">
                La chiave non si può salvare dalla UI: imposta API_SECRET_KEY nel .env e ricrea il backend.
              </p>
            )}
            <input
              id={`${id}-key`}
              type="password"
              autoComplete="new-password"
              value={key}
              onChange={(e) => setKey(e.target.value)}
              disabled={busy || !canStore}
              aria-describedby={canStore ? undefined : `${id}-reason`}
              placeholder={canStore ? 'Scrivi la nuova chiave (sola scrittura)' : 'imposta API_SECRET_KEY nel .env'}
              className={`${inputClass} font-mono`}
            />
          </div>

          <div className="grid gap-3 sm:grid-cols-2">
            {SEARCH_NUMBER_KEYS.map((field) => {
              const { label, min, max, hint } = NUMBERS[field];
              const shown = numbers[field] ?? String(settings[field].value);
              const problem = changed.includes(field) ? problems[field] : null;
              return (
                <div key={field} className="stack-y-1 min-w-0">
                  <FieldHead htmlFor={`${id}-${field}`} label={label} testKey={field} source={settings[field].source} onReset={() => resetField(field)} disabled={busy} />
                  <input
                    id={`${id}-${field}`}
                    type="text"
                    inputMode="decimal"
                    value={shown}
                    onChange={(e) => setNumbers((n) => ({ ...n, [field]: e.target.value }))}
                    disabled={busy}
                    aria-invalid={problem ? true : undefined}
                    className={`${inputClass} font-mono w-28`}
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
            <button type="button" onClick={save} disabled={!dirty || anyProblem || busy} aria-label="Salva la ricerca web" className={saveButtonClass}>
              <Save size={12} aria-hidden="true" /> Salva
            </button>
            {dirty && <span className="text-xs text-fg-muted">Ci sono modifiche non salvate.</span>}
          </div>
        </section>
      )}

      {settings && (
        <>
          <SearxngCard key={resets} settings={settings} apply={apply} busy={busy} />
          <div className="flex justify-end">
            <button type="button" onClick={resetAll} disabled={busy} aria-label="Ripristina il .env della ricerca web" className={secondaryButtonClass}>
              <Undo2 size={12} aria-hidden="true" /> Ripristina il .env
            </button>
          </div>
        </>
      )}
    </div>
  );
};
