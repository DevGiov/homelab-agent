import React, { useCallback, useEffect, useId, useState } from 'react';
import { Loader2, RefreshCw } from 'lucide-react';
import { listDevices, type Device } from '../../../api/devices';
import {
  getPerceptionSettings,
  getPerceptionStatus,
  listSources,
  patchPerceptionSettings,
  type PerceptionSettings,
  type PerceptionSource,
  type PerceptionStatus,
} from '../../../api/perception';
import { useConfirm } from '../../../hooks/useConfirm';
import { useFeedback } from '../../../hooks/useFeedback';
import { notifyProposalsChanged } from '../../../hooks/proposalEvents';
import { formatApiError } from '../../../utils/error';
import { settingsErrorMessage } from '../../../utils/settingsErrors';
import { sourceName } from '../../../utils/sourceName';
import { ConfirmDialog } from '../../ConfirmDialog';
import { Toggle } from '../../Toggle';
import { FeedbackLine } from '../FeedbackLine';
import { touchButtonClass, touchFieldClass, touchPrimaryClass, touchToggleClass } from '../touchStyles';
import { HoursFields } from './HoursFields';
import { HALF_HOURS_MESSAGE, joinHours, splitHours, type Hours } from './hours';
import { MailSection } from './MailSection';
import { SourceCard } from './SourceCard';
import { StatusSummary } from './StatusSummary';

const NUMBERS = [
  ['retention_days', 'Giorni per cui resta il testo', 'Da 1 a 90.', 1, 90],
  ['alerts_per_day', 'Avvisi al giorno che possono interrompere', 'Da 0 a 20.', 0, 20],
  ['mail_minutes', 'Ogni quanti minuti guardare la posta', 'Da 5 a 240.', 5, 240],
] as const;

type NumberKey = (typeof NUMBERS)[number][0];
type FieldKey = NumberKey | 'quiet_hours';

/** «Ascolto e sensori»: se la percezione è accesa, per quanto tiene il testo, le fonti, la posta e cosa sta facendo. */
export const PerceptionTab: React.FC<{ onOpenAutomations: () => void }> = ({ onOpenAutomations }) => {
  const id = useId();
  const [settings, setSettings] = useState<PerceptionSettings | null>(null);
  const [sources, setSources] = useState<PerceptionSource[] | null>(null);
  const [devices, setDevices] = useState<Device[]>([]);
  const [status, setStatus] = useState<PerceptionStatus | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [numbers, setNumbers] = useState<Partial<Record<NumberKey, string>>>({});
  const [quiet, setQuiet] = useState<Hours | null>(null);
  const [errors, setErrors] = useState<Partial<Record<FieldKey, string>>>({});
  const [busy, setBusy] = useState(false);
  const { feedback, notify } = useFeedback();
  const { confirm, dialog } = useConfirm();

  const readStatus = useCallback(async () => {
    try {
      setStatus(await getPerceptionStatus());
    } catch (err) {
      notify('error', `Stato non caricato: ${formatApiError(err)}`);
    }
  }, [notify]);

  const load = useCallback(async () => {
    setLoadError(null);
    try {
      const [next, found] = await Promise.all([getPerceptionSettings(), listSources()]);
      setSettings(next);
      setSources(found);
    } catch (err) {
      setLoadError(formatApiError(err));
    }
  }, []);

  useEffect(() => {
    void load();
    void readStatus();
    // Servono solo a dare un nome alle fonti
    listDevices().then(setDevices, () => {});
  }, [load, readStatus]);

  const toggleEnabled = async (enabled: boolean) => {
    if (
      enabled &&
      !(await confirm({
        title: "Accendere l'ascolto?",
        message: [
          'Ciò che arriva lo legge solo il modello locale.',
          "L'audio non si conserva mai.",
          `Il testo che non serve si cancella subito, il resto dopo ${settings?.retention_days.value} giorni.`,
          'Niente si fa senza il tuo sì.',
          'Chi viene registrato dovrebbe saperlo.',
        ].join('\n'),
        confirmLabel: 'Accendi',
      }))
    )
      return;
    setBusy(true);
    try {
      setSettings(await patchPerceptionSettings({ enabled }));
      notify('success', enabled ? 'Ascolto acceso.' : 'Ascolto spento.');
      notifyProposalsChanged();
      await readStatus();
    } catch (err) {
      notify('error', settingsErrorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  const changedNumbers = NUMBERS.map(([key]) => key).filter(
    (key) => numbers[key] !== undefined && numbers[key] !== String(settings?.[key].value),
  );
  const quietChanged = quiet !== null && joinHours(quiet) !== settings?.quiet_hours.value;

  /** Un campo alla volta: così l'errore del server sta accanto al suo campo, e gli altri si salvano lo stesso. */
  const save = async () => {
    setBusy(true);
    const failed: Partial<Record<FieldKey, string>> = {};
    const patch = async (key: FieldKey, value: number | string, saved: () => void) => {
      try {
        setSettings(await patchPerceptionSettings({ [key]: value }));
        saved();
      } catch (err) {
        failed[key] = settingsErrorMessage(err);
      }
    };
    for (const key of changedNumbers) {
      const written = numbers[key]!.trim();
      // Number('') è 0: un campo vuoto non è «zero avvisi»
      if (!written) failed[key] = 'Scrivi un numero.';
      else await patch(key, Number(written), () => setNumbers(({ [key]: _saved, ...rest }) => rest));
    }
    if (quietChanged) {
      const joined = joinHours(quiet);
      if (joined === null) failed.quiet_hours = HALF_HOURS_MESSAGE;
      else await patch('quiet_hours', joined, () => setQuiet(null));
    }
    setErrors(failed);
    if (Object.keys(failed).length === 0) notify('success', 'Impostazioni salvate.');
    setBusy(false);
  };

  // Le caselle di posta hanno la loro sezione
  const listening = sources?.filter((s) => !s.source_id.startsWith('mail:'));

  const replaceSource = (next: PerceptionSource) =>
    setSources((current) => current?.map((s) => (s.source_id === next.source_id ? next : s)) ?? null);

  return (
    <div className="stack-y-4">
      <ConfirmDialog {...dialog} />
      <p className="text-xs text-fg-muted leading-relaxed">
        Altoparlanti, orologi e sensori possono mandare ciò che sentono e rilevano. Da lì nascono le proposte, che decidi tu.
      </p>
      <FeedbackLine feedback={feedback} />

      {loadError && (
        <div role="alert" className="rounded-lg border border-rose-800/60 bg-rose-950/40 p-2.5 text-xs text-rose-300 stack-y-2">
          <p className="[overflow-wrap:anywhere]">Impostazioni non caricate: {loadError}</p>
          <button type="button" onClick={load} className={touchButtonClass}>
            Riprova
          </button>
        </div>
      )}
      {!settings && !loadError && (
        <p className="flex items-center gap-2 text-xs text-fg-muted">
          <Loader2 size={13} className="animate-spin" aria-hidden="true" /> Caricamento...
        </p>
      )}

      {settings && (
        <section className="stack-y-3 rounded-xl border border-border bg-panel/60 p-3">
          <div className="flex items-start justify-between gap-4">
            <div className="min-w-0 text-xs">
              <p id={`${id}-enabled`} className="font-semibold text-fg">Ascolto acceso</p>
              <p id={`${id}-enabled-help`} className="text-fg-muted">
                {settings.enabled.value ? 'Ciò che le fonti mandano viene letto.' : 'Spento: non si raccoglie niente.'}
              </p>
            </div>
            <div className="pt-2 pr-2 shrink-0">
              <Toggle
                checked={settings.enabled.value}
                onChange={(on) => void toggleEnabled(on)}
                disabled={busy}
                label="Ascolto acceso"
                describedBy={`${id}-enabled-help`}
                className={touchToggleClass}
              />
            </div>
          </div>

          {NUMBERS.map(([key, label, help, min, max]) => (
            <div key={key} className="stack-y-1">
              <label htmlFor={`${id}-${key}`} className="text-xs font-semibold text-fg">{label}</label>
              <input
                id={`${id}-${key}`}
                type="number"
                inputMode="numeric"
                min={min}
                max={max}
                value={numbers[key] ?? String(settings[key].value)}
                aria-describedby={`${id}-${key}-help`}
                onChange={(e) => setNumbers((n) => ({ ...n, [key]: e.target.value }))}
                className={touchFieldClass}
              />
              <p id={`${id}-${key}-help`} className="text-xs text-fg-muted">{help}</p>
              {errors[key] && <p role="alert" className="text-xs text-rose-400 [overflow-wrap:anywhere]">{errors[key]}</p>}
            </div>
          ))}

          <HoursFields
            legend="Orari senza interruzioni"
            help="Ora di Roma. In questi orari nessun avviso ti interrompe."
            value={quiet ?? splitHours(settings.quiet_hours.value)}
            onChange={setQuiet}
            error={errors.quiet_hours}
          />

          {(changedNumbers.length > 0 || quietChanged) && (
            <button type="button" onClick={save} disabled={busy} className={touchPrimaryClass}>
              Salva
            </button>
          )}
        </section>
      )}

      {listening && (
        <section className="stack-y-2" aria-labelledby={`${id}-sources`}>
          <h3 id={`${id}-sources`} className="text-xs font-semibold text-fg">Da dove ascolta</h3>
          {listening.length === 0 ? (
            <p className="text-xs text-fg-muted">
              Ancora nessuna fonte: un dispositivo o un sensore compare qui dopo il primo invio.
            </p>
          ) : (
            <ul className="stack-y-2">
              {listening.map((source) => (
                <SourceCard
                  key={source.source_id}
                  source={source}
                  name={sourceName(source.source_id, devices)}
                  confirm={confirm}
                  onChanged={replaceSource}
                />
              ))}
            </ul>
          )}
        </section>
      )}

      {settings && <MailSection listening={settings.enabled.value} onOpenAutomations={onOpenAutomations} />}

      {status && (
        <section className="stack-y-2" aria-labelledby={`${id}-status`}>
          <div className="flex items-center justify-between gap-2">
            <h3 id={`${id}-status`} className="text-xs font-semibold text-fg">Cosa sta facendo</h3>
            <button type="button" onClick={readStatus} className={touchButtonClass}>
              <RefreshCw size={14} aria-hidden="true" /> Aggiorna
            </button>
          </div>
          <StatusSummary status={status} />
        </section>
      )}
    </div>
  );
};
