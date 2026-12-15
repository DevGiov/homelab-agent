import React, { useCallback, useEffect, useId, useState } from 'react';
import { Loader2, RefreshCw, Save, Undo2 } from 'lucide-react';
import {
  getSection,
  MEMORY_THRESHOLD_MAX,
  MEMORY_THRESHOLD_MIN,
  patchSection,
  resetSection,
  type MemorySettings,
  type MemorySettingsPatch,
} from '../../../api/settings';
import { useConfirm } from '../../../hooks/useConfirm';
import { useFeedback } from '../../../hooks/useFeedback';
import { formatApiError } from '../../../utils/error';
import { settingsErrorMessage } from '../../../utils/settingsErrors';
import { ConfirmDialog } from '../../ConfirmDialog';
import { Toggle } from '../../Toggle';
import { FieldHead } from '../channels/channelParts';
import { saveButtonClass, secondaryButtonClass } from '../channels/channelStyles';
import { inputClass } from '../providers/providerStyles';

const MIN_PERCENT = Math.round(MEMORY_THRESHOLD_MIN * 100);
const MAX_PERCENT = Math.round(MEMORY_THRESHOLD_MAX * 100);

/** Scheda "Memoria" (W23): compattazione automatica della conversazione. Le modifiche valgono dal turno successivo. */
export const MemoryTab: React.FC = () => {
  const [settings, setSettings] = useState<MemorySettings | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [draft, setDraft] = useState<string | null>(null);
  const { feedback, notify } = useFeedback();
  const { confirm, dialog } = useConfirm();
  const id = useId();

  const load = useCallback(async () => {
    try {
      setSettings(await getSection<MemorySettings>('memory'));
    } catch (err) {
      notify('error', `Impostazioni della memoria non caricate: ${formatApiError(err)}`);
    }
    setLoading(false);
  }, [notify]);

  useEffect(() => {
    load();
  }, [load]);

  const apply = async (patch: MemorySettingsPatch, success: string): Promise<boolean> => {
    setBusy(true);
    try {
      setSettings(await patchSection<MemorySettings>('memory', patch));
      notify('success', success);
      return true;
    } catch (err) {
      notify('error', settingsErrorMessage(err));
      return false;
    } finally {
      setBusy(false);
    }
  };

  const reset = async () => {
    if (!(await confirm({ message: 'Ripristinare la memoria al .env? Le modifiche fatte dalla UI vengono tolte.', confirmLabel: 'Ripristina' }))) return;
    setBusy(true);
    try {
      setSettings(await resetSection<MemorySettings>('memory'));
      setDraft(null);
      notify('success', 'Impostazioni ripristinate al .env.');
    } catch (err) {
      notify('error', settingsErrorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  const savedPercent = settings ? Math.round(settings.autocompact_threshold.value * 100) : 0;
  const text = draft ?? String(savedPercent);
  const percent = Number(text.trim());
  const changed = draft !== null && text.trim() !== String(savedPercent);
  const problem =
    changed && !(/^\d+$/.test(text.trim()) && percent >= MIN_PERCENT && percent <= MAX_PERCENT)
      ? `Scrivi un numero intero da ${MIN_PERCENT} a ${MAX_PERCENT}.`
      : null;

  return (
    <div className="stack-y-3">
      <ConfirmDialog {...dialog} />
      <div className="flex items-start justify-between gap-3">
        <p className="text-xs text-fg-muted leading-relaxed min-w-0">
          Il contesto della conversazione. Quando i messaggi vecchi non entrano più nella finestra del modello, l'agente li riassume e
          tiene il riepilogo. I valori vengono dal <code>.env</code> finché non li cambi qui; valgono dal turno successivo.
        </p>
        <button
          type="button"
          onClick={() => {
            setLoading(true);
            load();
          }}
          disabled={loading}
          aria-label="Ricarica le impostazioni della memoria"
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

      {settings && (
        <section className="bg-panel/70 border border-border rounded-xl p-3.5 stack-y-3" aria-labelledby={`${id}-title`} data-testid="memory-card">
          <h3 id={`${id}-title`} className="text-xs font-semibold text-fg">
            Compattazione della conversazione
          </h3>

          <div className="stack-y-1">
            <FieldHead
              label="Compatta da sola"
              testKey="autocompact"
              source={settings.autocompact.source}
              onReset={() => apply({ fields: { autocompact: null } }, 'Il campo è tornato al valore del .env.')}
              disabled={busy}
            />
            <div className="flex items-center gap-2">
              <Toggle
                checked={settings.autocompact.value}
                onChange={(autocompact) => apply({ fields: { autocompact } }, autocompact ? 'Compattazione automatica accesa.' : 'Compattazione automatica spenta.')}
                disabled={busy}
                label="Compatta da sola"
              />
              <span className="text-xs font-medium text-fg-muted">{settings.autocompact.value ? 'Accesa' : 'Spenta'}</span>
            </div>
            <p className="text-xs text-fg-muted">
              Spenta, i messaggi vecchi non vengono mai riassunti da soli: restano fuori dal prompt quando non ci stanno, e il misuratore del
              contesto lo dice. Si può sempre compattare a mano con «Compatta ora» o con <code>/compact</code>.
            </p>
          </div>

          <div className="stack-y-1">
            <FieldHead
              htmlFor={`${id}-threshold`}
              label="Soglia (quota della finestra)"
              testKey="autocompact_threshold"
              source={settings.autocompact_threshold.source}
              onReset={async () => {
                if (await apply({ fields: { autocompact_threshold: null } }, 'Il campo è tornato al valore del .env.')) setDraft(null);
              }}
              disabled={busy}
            />
            <div className="flex items-center gap-1.5">
              <input
                id={`${id}-threshold`}
                type="number"
                inputMode="numeric"
                min={MIN_PERCENT}
                max={MAX_PERCENT}
                value={text}
                onChange={(e) => setDraft(e.target.value)}
                disabled={busy}
                aria-invalid={problem ? true : undefined}
                className={`${inputClass} font-mono w-24`}
              />
              <span className="text-xs text-fg-muted">%</span>
            </div>
            <p className="text-xs text-fg-muted">
              Da {MIN_PERCENT}% a {MAX_PERCENT}%; predefinita 80%. Si riassume quando i messaggi non riassunti, con il resto del prompt,
              supererebbero questa quota della finestra del modello. Se il provider non dichiara la finestra, valgono i limiti fissi: 20
              messaggi o circa 6000 token.
            </p>
            {problem && (
              <p role="alert" className="text-xs text-rose-300">
                {problem}
              </p>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={async () => {
                if (await apply({ fields: { autocompact_threshold: percent / 100 } }, 'Soglia salvata.')) setDraft(null);
              }}
              disabled={!changed || !!problem || busy}
              aria-label="Salva la soglia"
              className={saveButtonClass}
            >
              <Save size={12} aria-hidden="true" /> Salva
            </button>
            <button type="button" onClick={reset} disabled={busy} aria-label="Ripristina il .env della memoria" className={`${secondaryButtonClass} ml-auto`}>
              <Undo2 size={12} aria-hidden="true" /> Ripristina il .env
            </button>
          </div>
        </section>
      )}
    </div>
  );
};
