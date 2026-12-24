import React, { useId } from 'react';
import { Loader2, Save, Square, Undo2, Volume2 } from 'lucide-react';
import type { RoleModelSettings, VoiceEngine, VoiceSettings } from '../../../api/settings';
import { useFeedback, type Notify } from '../../../hooks/useFeedback';
import { useModelCatalog } from '../../../hooks/useModelCatalog';
import { useSettingsSection } from '../../../hooks/useSettingsSection';
import { useSpeech } from '../../../hooks/useSpeech';
import { FieldHead } from '../channels/channelParts';
import { saveButtonClass, secondaryButtonClass } from '../channels/channelStyles';
import { ModelField } from '../providers/ModelField';
import { inputClass } from '../providers/providerStyles';
import { CallRecordings } from './CallRecordings';

const SAMPLE = 'Ciao! Il backup è finito alle 5:12: ho copiato 384 file, senza errori. Vuoi che controlli altro?';

const LANGUAGES: Array<[string, string]> = [['', 'Decide il modello'], ['it', 'Italiano'], ['en', 'Inglese'], ['es', 'Spagnolo'], ['fr', 'Francese'], ['de', 'Tedesco']];

const PAUSES = [400, 600, 800, 1000, 1500];

const cardClass = 'bg-panel/70 border border-border rounded-xl p-3.5 stack-y-4';

type Section = Pick<ReturnType<typeof useSettingsSection>, 'busy' | 'dirty' | 'valueOf' | 'sourceOf' | 'change' | 'save' | 'resetField' | 'resetAll'>;

/** Etichetta con l'origine del valore, il controllo e una riga di spiegazione. */
const Row: React.FC<{ section: Section; field: string; label: string; hint?: string; htmlFor?: string; children: React.ReactNode }> = ({
  section, field, label, hint, htmlFor, children,
}) => (
  <div className="stack-y-1 min-w-0">
    <FieldHead htmlFor={htmlFor} label={label} testKey={field} source={section.sourceOf(field)} onReset={() => section.resetField(field)} disabled={section.busy} />
    {children}
    {hint && <p className="text-xs text-fg-muted">{hint}</p>}
  </div>
);

const Actions: React.FC<{ section: Section; name: string; children?: React.ReactNode }> = ({ section, name, children }) => (
  <div className="flex flex-wrap items-center gap-2">
    <button type="button" onClick={section.save} disabled={!section.dirty || section.busy} aria-label={`Salva ${name}`} className={saveButtonClass}>
      <Save size={12} aria-hidden="true" /> Salva
    </button>
    {children}
    {section.dirty && <span className="text-xs text-fg-muted">Ci sono modifiche non salvate.</span>}
    <button type="button" onClick={section.resetAll} disabled={section.busy} aria-label={`Ripristina il .env per ${name}`} className={`${secondaryButtonClass} ml-auto`}>
      <Undo2 size={12} aria-hidden="true" /> Ripristina il .env
    </button>
  </div>
);

const Loading = () => (
  <p className="flex items-center gap-2 text-xs text-fg-muted">
    <Loader2 size={13} className="animate-spin" aria-hidden="true" /> Caricamento...
  </p>
);

type ModelsOf = (provider: string) => string[];

/** Chi fa un lavoro della voce: un modello del provider locale (sulla scheda video) o un server a parte (sulla CPU). */
const EnginePicker: React.FC<{ section: Section; field: string; label: string; server: string; env: string; configured: boolean; reachable: boolean }> = ({
  section, field, label, server, env, configured, reachable,
}) => {
  const id = useId();
  const engine = section.valueOf(field) as VoiceEngine;
  const options: Array<{ value: VoiceEngine; label: string; hint: string; disabled?: boolean }> = [
    { value: 'model', label: 'Un modello', hint: 'Del provider locale: usa la scheda video.' },
    {
      value: 'server',
      label: server,
      hint: !configured ? `Non configurato: imposta ${env} nel .env.` : reachable ? 'Usa solo la CPU.' : 'Configurato, ma ora non risponde.',
      disabled: !configured,
    },
  ];
  return (
    <Row section={section} field={field} label={label}>
      <div role="radiogroup" aria-label={label} className="grid gap-2 sm:grid-cols-2">
        {options.map((e) => (
          <label
            key={e.value}
            className={`flex items-start gap-2 rounded-lg border p-2.5 ${engine === e.value ? 'border-accent bg-accent/10' : 'border-border'} ${e.disabled ? 'opacity-60' : 'cursor-pointer'}`}
          >
            <input type="radio" name={id} checked={engine === e.value} onChange={() => section.change(field, e.value)} disabled={section.busy || e.disabled} aria-describedby={`${id}-${e.value}`} aria-label={e.label} className="mt-0.5" />
            <span className="min-w-0 text-xs">
              <span className="block font-medium text-fg">{e.label}</span>
              <span id={`${id}-${e.value}`} className="block text-fg-muted">{e.hint}</span>
            </span>
          </label>
        ))}
      </div>
    </Row>
  );
};

const VoiceCard: React.FC<{ notify: Notify; modelsOf: ModelsOf }> = ({ notify, modelsOf }) => {
  const id = useId();
  const section = useSettingsSection<VoiceSettings>('voice', notify);
  const { speaking, speak, stop } = useSpeech((message) => notify('error', message));
  const { settings, valueOf, change, busy, dirty } = section;
  if (!settings) return <Loading />;

  const { status } = settings;
  const models = modelsOf(status.provider);
  const engine = valueOf('speech_engine') as VoiceEngine;
  const canSpeak = engine === 'server' ? status.server_configured : valueOf('speech_model') !== '' || valueOf('listen_model') !== '';
  const language = valueOf('language');
  const serverVoice = valueOf('server_voice');

  return (
    <section className={cardClass} aria-labelledby={`${id}-heading`} data-testid="voice-card">
      <h3 id={`${id}-heading`} className="text-xs font-semibold text-fg">Voce</h3>

      <EnginePicker section={section} field="listen_engine" label="Chi ascolta" server="Server di trascrizione" env="LISTEN_URL" configured={status.listen_server_configured} reachable={status.listen_server_reachable} />

      {valueOf('listen_engine') === 'model' && (
        <Row section={section} field="listen_model" label="Modello che ascolta" htmlFor={`${id}-listen`} hint="Trascrive il microfono della chat e le note vocali di Telegram.">
          <ModelField id={`${id}-listen`} value={valueOf('listen_model')} onChange={(v) => change('listen_model', v)} options={models} disabled={busy} emptyLabel="Nessuno: niente microfono e note vocali" />
        </Row>
      )}

      <Row section={section} field="check_heard" label="Controllo di ciò che ha sentito" hint="Il modello della conversazione corregge le parole sentite male e scarta i rumori diventati parole. Aggiunge circa 0,3 secondi.">
        <label className="flex items-center gap-2 text-xs text-fg cursor-pointer">
          <input type="checkbox" checked={valueOf('check_heard') === 'on'} onChange={(e) => change('check_heard', e.target.checked ? 'on' : 'off')} disabled={busy} />
          Controlla le parole prima di usarle
        </label>
      </Row>

      {valueOf('check_heard') === 'on' && (
        <Row section={section} field="vocabulary" label="Parole che uso spesso" htmlFor={`${id}-vocabulary`} hint="Nomi e termini che vengono sentiti male, separati da virgole: il controllo li riconosce dal suono.">
          <textarea id={`${id}-vocabulary`} rows={3} value={valueOf('vocabulary')} onChange={(e) => change('vocabulary', e.target.value)} placeholder="homelab, Proxmox, Qwen4, V100" disabled={busy} spellCheck={false} maxLength={2000} className={`${inputClass} resize-y`} />
        </Row>
      )}

      <EnginePicker section={section} field="speech_engine" label="Chi legge le risposte" server="Server di sintesi" env="SPEECH_URL" configured={status.server_configured} reachable={status.server_reachable} />

      {engine === 'model' ? (
        <div className="grid gap-3 sm:grid-cols-2">
          <Row section={section} field="speech_model" label="Modello che legge" htmlFor={`${id}-speech`}>
            <ModelField id={`${id}-speech`} value={valueOf('speech_model')} onChange={(v) => change('speech_model', v)} options={models} disabled={busy} emptyLabel="Lo stesso che ascolta" />
          </Row>
          <Row section={section} field="voice_name" label="Voce del modello" htmlFor={`${id}-voice`}>
            <input id={`${id}-voice`} type="text" value={valueOf('voice_name')} onChange={(e) => change('voice_name', e.target.value)} placeholder="La sua predefinita" disabled={busy} autoComplete="off" spellCheck={false} className={`${inputClass} font-mono`} />
          </Row>
        </div>
      ) : (
        <Row section={section} field="server_voice" label="Voce del server" htmlFor={`${id}-server-voice`}>
          <select id={`${id}-server-voice`} value={serverVoice} onChange={(e) => change('server_voice', e.target.value)} disabled={busy} className={inputClass}>
            <option value="">La prima dell'elenco</option>
            {[...new Set([...status.server_voices, serverVoice])].filter(Boolean).map((v) => (
              <option key={v} value={v}>{v}</option>
            ))}
          </select>
        </Row>
      )}

      <Row section={section} field="language" label="Lingua" htmlFor={`${id}-language`} hint="In italiano i numeri si leggono scritti in lettere, così la voce non li sbaglia.">
        <select id={`${id}-language`} value={language} onChange={(e) => change('language', e.target.value)} disabled={busy} className={inputClass}>
          {(LANGUAGES.some(([code]) => code === language) ? LANGUAGES : [...LANGUAGES, [language, language] as [string, string]]).map(([code, label]) => (
            <option key={code} value={code}>{label}</option>
          ))}
        </select>
      </Row>

      <Row section={section} field="call_pause_ms" label="Pausa di fine frase nella chiamata" htmlFor={`${id}-pause`} hint="Più è breve, prima arriva la risposta; se ti interrompe mentre pensi, allungala.">
        <select id={`${id}-pause`} value={valueOf('call_pause_ms')} onChange={(e) => change('call_pause_ms', e.target.value)} disabled={busy} className={inputClass}>
          {[...new Set([...PAUSES, Number(valueOf('call_pause_ms'))])].sort((a, b) => a - b).map((ms) => (
            <option key={ms} value={ms}>{(ms / 1000).toLocaleString('it')} s</option>
          ))}
        </select>
      </Row>

      <Row section={section} field="keep_call_audio" label="Audio delle chiamate" hint="Serve a misurare quanto bene viene capita la tua voce. Si conservano solo le frasi delle chiamate (non la dettatura), su questo server, per 24 ore. Spegnendo l'opzione si cancellano.">
        <label className="flex items-start gap-2 text-xs text-fg cursor-pointer">
          <input type="checkbox" checked={valueOf('keep_call_audio') === 'on'} onChange={(e) => change('keep_call_audio', e.target.checked ? 'on' : 'off')} disabled={busy} className="mt-0.5 shrink-0" />
          <span className="min-w-0">Conserva l'audio delle chiamate per un giorno</span>
        </label>
      </Row>
      <CallRecordings saved={String(settings.keep_call_audio.value)} notify={notify} />

      <Actions section={section} name="la voce">
        <button
          type="button"
          onClick={() => (speaking ? stop() : void speak('sample', SAMPLE))}
          disabled={!speaking && (dirty || busy || !canSpeak)}
          aria-busy={speaking?.state === 'loading'}
          title={dirty ? 'Salva prima di provare' : undefined}
          className={secondaryButtonClass}
        >
          {speaking?.state === 'loading' ? <Loader2 size={12} className="animate-spin" aria-hidden="true" /> : speaking ? <Square size={12} aria-hidden="true" /> : <Volume2 size={12} aria-hidden="true" />}
          {speaking ? 'Ferma' : 'Ascolta una prova'}
        </button>
      </Actions>
    </section>
  );
};

const RolesCard: React.FC<{ notify: Notify; modelsOf: ModelsOf }> = ({ notify, modelsOf }) => {
  const id = useId();
  const section = useSettingsSection<RoleModelSettings>('models', notify);
  if (!section.settings) return <Loading />;

  const { provider, roles } = section.settings.status;
  const models = modelsOf(provider);
  const field = ({ role, description }: { role: string; description: string }) => (
    <Row key={role} section={section} field={role} label={description} htmlFor={`${id}-${role}`}>
      <ModelField id={`${id}-${role}`} value={section.valueOf(role)} onChange={(v) => section.change(role, v)} options={models} disabled={section.busy} emptyLabel="Quello della conversazione" />
    </Row>
  );
  const isTitle = (r: { role: string }) => r.role === 'title';

  return (
    <section className={cardClass} aria-labelledby={`${id}-heading`} data-testid="roles-card">
      <div className="stack-y-1">
        <h3 id={`${id}-heading`} className="text-xs font-semibold text-fg">Modelli dei compiti di servizio</h3>
        <p className="text-xs text-fg-muted leading-relaxed">
          Un altro modello del provider locale può fare un compito al posto di quello della conversazione. Se sta sulla stessa scheda video di un modello già caricato, a ogni uso i due si scambiano: servono
          alcuni secondi.
        </p>
      </div>
      {roles.filter(isTitle).map(field)}
      <details className="text-xs">
        <summary className="cursor-pointer text-fg-muted hover:text-fg">Altri compiti</summary>
        <div className="stack-y-4 mt-3">{roles.filter((r) => !isTitle(r)).map(field)}</div>
      </details>
      <Actions section={section} name="i modelli" />
    </section>
  );
};

/** Scheda "Voce e modelli": chi ascolta e chi legge, e quale modello fa i compiti di servizio (titoli, router, riassunti). */
export const VoiceTab: React.FC = () => {
  const { feedback, notify } = useFeedback();
  const { providers } = useModelCatalog();
  const modelsOf: ModelsOf = (name) => providers.find((p) => p.name === name)?.models.map((m) => m.id) ?? [];

  return (
    <div className="stack-y-3">
      <p className="text-xs text-fg-muted leading-relaxed">
        I valori vengono dal <code>.env</code> finché non li cambi qui. Le modifiche valgono subito.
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
      <VoiceCard notify={notify} modelsOf={modelsOf} />
      <RolesCard notify={notify} modelsOf={modelsOf} />
    </div>
  );
};
