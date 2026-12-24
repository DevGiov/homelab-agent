import React, { useCallback, useEffect, useId, useState } from 'react';
import { CheckCircle2, Loader2, PlugZap, Save, Undo2, XCircle } from 'lucide-react';
import {
  getSection,
  patchSection,
  resetSection,
  testDefaultMcpServer,
  type DefaultMcpDraft,
  type DefaultMcpSettings,
  type DefaultMcpTest,
} from '../../../api/settings';
import type { Confirm } from '../../../hooks/useConfirm';
import { confirmedPatch } from '../../../utils/confirmedPatch';
import { settingsErrorMessage } from '../../../utils/settingsErrors';
import { FieldHead } from '../channels/channelParts';
import { saveButtonClass, secondaryButtonClass } from '../channels/channelStyles';
import { inputClass, labelClass, secretStatus } from '../providers/providerStyles';

const RESET_MESSAGE =
  "Tornare al .env? L'indirizzo e la chiave salvati qui vengono tolti. Se l'indirizzo cambia, la sensibilità dei dati e le " +
  'impostazioni dei tool di questo server tornano quelle di un server nuovo, e i permessi dati ai tool MCP vanno ridati.';

interface Props {
  confirm: Confirm;
  /** Salvato o ripristinato: lo stato del server dopo il cambio. */
  onSaved: (settings: DefaultMcpSettings, message: string) => void;
  onClose: () => void;
}

/** Indirizzo e chiave del server MCP predefinito (sezione `metamcp`), con la prova prima di salvare. */
export const DefaultServerForm: React.FC<Props> = ({ confirm, onSaved, onClose }) => {
  const id = useId();
  const [settings, setSettings] = useState<DefaultMcpSettings | null>(null);
  const [url, setUrl] = useState('');
  const [key, setKey] = useState('');
  const [removeKey, setRemoveKey] = useState(false);
  const [test, setTest] = useState<DefaultMcpTest | null>(null);
  const [testing, setTesting] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const next = await getSection<DefaultMcpSettings>('metamcp');
      setSettings(next);
      setUrl(next.url.value);
    } catch (err) {
      setError(settingsErrorMessage(err));
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const secret = settings?.secrets.api_key;
  const canStore = settings?.can_store_secrets ?? false;
  const urlChanged = settings !== null && url.trim() !== settings.url.value;

  /** Ciò che la bozza cambia: la chiave si manda solo se scritta, o `null` per toglierla. */
  const draft = (): DefaultMcpDraft => ({
    ...(urlChanged && { fields: { url: url.trim() } }),
    ...(removeKey ? { secrets: { api_key: null } } : key !== '' && { secrets: { api_key: key } }),
  });
  const dirty = urlChanged || removeKey || key !== '';

  const runTest = async () => {
    setTesting(true);
    setTest(null);
    try {
      setTest(await testDefaultMcpServer(draft()));
    } catch (err) {
      setTest({ ok: false, tools: null, error: settingsErrorMessage(err) });
    } finally {
      setTesting(false);
    }
  };

  const run = async (call: () => Promise<DefaultMcpSettings | null>, message: string) => {
    setBusy(true);
    setError(null);
    try {
      const next = await call();
      if (next !== null) onSaved(next, message);
    } catch (err) {
      setError(settingsErrorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!dirty || busy) return;
    const body = draft();
    run(
      () => confirmedPatch((confirmed) => patchSection<DefaultMcpSettings>('metamcp', { ...body, ...(confirmed && { confirm: true }) }), confirm),
      'Server predefinito salvato.',
    );
  };

  const reset = async () => {
    if (await confirm({ message: RESET_MESSAGE, confirmLabel: 'Ripristina' })) {
      await run(() => resetSection<DefaultMcpSettings>('metamcp'), 'Server predefinito ripristinato al .env.');
    }
  };

  return (
    <form onSubmit={submit} noValidate aria-label="Server predefinito" data-testid="default-server-form" className="p-3 border-t border-accent/40 bg-accent/5 stack-y-3">
      {!settings ? (
        !error && (
          <p className="flex items-center gap-2 text-xs text-fg-muted">
            <Loader2 size={13} className="animate-spin" aria-hidden="true" /> Caricamento...
          </p>
        )
      ) : (
        <>
          {settings.status.key_withheld && (
            <p className="text-xs text-amber-300">La chiave del .env non viene mandata a questo indirizzo, che non è il suo.</p>
          )}
          <div className="stack-y-1 min-w-0">
            <FieldHead htmlFor={`${id}-url`} label="Indirizzo (Streamable HTTP)" testKey="metamcp_url" source={settings.url.source} />
            <input
              id={`${id}-url`}
              type="url"
              autoFocus
              value={url}
              onChange={(e) => {
                setUrl(e.target.value);
                setTest(null);
              }}
              disabled={busy}
              placeholder="http://mcp.example.local:8000/mcp"
              aria-describedby={`${id}-url-hint`}
              className={`${inputClass} font-mono`}
            />
            <p id={`${id}-url-hint`} className="text-xs text-fg-muted">
              Riceve gli argomenti delle chiamate ai tool; vuoto = nessun server predefinito.
            </p>
          </div>

          <div className="stack-y-1 min-w-0">
            <label htmlFor={`${id}-key`} className={labelClass}>
              Chiave
            </label>
            <p className="text-xs text-fg-muted" data-testid="secret-api_key">
              {secretStatus(secret)}
            </p>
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
              onChange={(e) => {
                setKey(e.target.value);
                setTest(null);
              }}
              disabled={busy || removeKey || !canStore}
              aria-describedby={canStore ? undefined : `${id}-reason`}
              placeholder={canStore ? 'Scrivi la nuova chiave (sola scrittura)' : 'imposta API_SECRET_KEY nel .env'}
              className={`${inputClass} font-mono`}
            />
            {secret?.source === 'ui' && (
              <label className="flex items-center gap-1.5 text-xs text-fg-muted cursor-pointer">
                <input
                  type="checkbox"
                  checked={removeKey}
                  disabled={busy}
                  onChange={(e) => {
                    setRemoveKey(e.target.checked);
                    setKey('');
                    setTest(null);
                  }}
                />
                Rimuovi la chiave salvata dalla UI
              </label>
            )}
            {urlChanged && url.trim() !== '' && secret?.set && key === '' && !removeKey && (
              <p className="text-xs text-amber-300">La chiave è legata al suo indirizzo: con un indirizzo nuovo scrivila di nuovo.</p>
            )}
          </div>
        </>
      )}

      {test && (
        <p
          role="status"
          className={`p-2 rounded-lg text-xs flex items-start gap-1.5 border ${
            test.ok ? 'bg-emerald-950/40 border-emerald-800/60 text-emerald-300' : 'bg-rose-950/40 border-rose-800/60 text-rose-300'
          }`}
        >
          {test.ok ? <CheckCircle2 size={13} className="shrink-0 mt-px" aria-hidden="true" /> : <XCircle size={13} className="shrink-0 mt-px" aria-hidden="true" />}
          <span className="min-w-0 break-words">{test.ok ? `Il server risponde: ${test.tools} tool.` : test.error}</span>
        </p>
      )}
      {error && (
        <p role="alert" className="p-2 rounded-lg text-xs break-words bg-rose-950/40 border border-rose-800/60 text-rose-300">
          {error}
        </p>
      )}

      <div className="flex flex-wrap items-center gap-2">
        <button type="button" onClick={runTest} disabled={!settings || testing || busy} className={secondaryButtonClass}>
          {testing ? <Loader2 size={12} className="animate-spin" aria-hidden="true" /> : <PlugZap size={12} aria-hidden="true" />}
          Prova la connessione
        </button>
        <button type="submit" disabled={!dirty || busy} className={saveButtonClass}>
          {busy ? <Loader2 size={12} className="animate-spin" aria-hidden="true" /> : <Save size={12} aria-hidden="true" />}
          Salva
        </button>
        <button type="button" onClick={onClose} className="px-2.5 py-1.5 rounded-lg text-xs text-fg-muted hover:text-fg cursor-pointer">
          Annulla
        </button>
        <button
          type="button"
          onClick={reset}
          disabled={busy || (settings?.url.source !== 'ui' && secret?.source !== 'ui')}
          className={`${secondaryButtonClass} ml-auto`}
        >
          <Undo2 size={12} aria-hidden="true" /> Ripristina il .env
        </button>
      </div>
    </form>
  );
};
