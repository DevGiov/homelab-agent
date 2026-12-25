import React, { useEffect, useState } from 'react';
import { Check, Key, Plus, RefreshCw, Shield } from 'lucide-react';
import { useConfirm } from '../../../hooks/useConfirm';
import type { Notify } from '../../../hooks/useFeedback';
import { useIntegrations } from '../../../hooks/useIntegrations';
import { ConfirmDialog } from '../../ConfirmDialog';
import { touchButtonClass } from '../../settings/touchStyles';
import { IntegrationForm } from './IntegrationForm';
import { FIRST_MAILBOX_ID, INTEGRATION_SPECS, mailboxSpec, newMailboxId } from './specs';

const GUARANTEES = [
  [
    'Nessun Invio Automatico',
    "l'agente può leggere le email e creare bozze di risposta (Draft), ma non invierà mai email senza autorizzazione esplicita.",
  ],
  ['Cifratura AES a Riposo', 'tutte le password e token sono memorizzati cifrati con Fernet AES nel database dedicato delle automazioni.'],
  ['Segreti limitati per workflow', 'ogni workflow accede solo ai segreti dichiarati esplicitamente nella propria policy dei permessi.'],
];

/** Credenziali dei servizi esterni usati dalle automazioni. */
export const IntegrationsTab: React.FC<{ onFeedback: Notify }> = ({ onFeedback }) => {
  const { confirm, dialog } = useConfirm();
  const actions = useIntegrations(onFeedback, confirm);
  // Le card di caselle aggiunte con il pulsante e non ancora salvate
  const [drafts, setDrafts] = useState<string[]>([]);
  const saved = actions.integrations.filter((i) => i.service_type === 'email').map((i) => i.id);
  const open = [...new Set([...saved, ...drafts])];
  const mailboxIds = open.length > 0 ? open : [FIRST_MAILBOX_ID];
  const unsaved = mailboxIds.filter((id) => !saved.includes(id));

  // Una casella salvata non è più una bozza: eliminandola, la sua card deve sparire
  useEffect(() => {
    setDrafts((prev) => {
      const ids = actions.integrations.map((i) => i.id);
      const rest = prev.filter((id) => !ids.includes(id));
      return rest.length === prev.length ? prev : rest;
    });
  }, [actions.integrations]);

  const card = (spec: ReturnType<typeof mailboxSpec>, onDiscard?: () => void) => {
    const integration = actions.integrations.find((i) => i.id === spec.id);
    // La key rimonta il form quando il backend restituisce dati nuovi, così i campi riflettono lo stato salvato
    return (
      <IntegrationForm
        key={`${spec.id}:${integration?.updated_at ?? 'new'}`}
        spec={spec}
        integration={integration}
        actions={actions}
        onDiscard={onDiscard}
      />
    );
  };

  return (
    <div className="stack-y-6">
      <ConfirmDialog {...dialog} />
      <div className="p-4 rounded-2xl bg-panel border border-border/80 flex items-start justify-between gap-3 shadow-xs">
        <div className="flex items-start gap-3">
          <div className="w-9 h-9 rounded-xl bg-accent/15 border border-accent/30 flex items-center justify-center text-accent-text shrink-0 mt-0.5">
            <Key size={18} />
          </div>
          <div>
            <h3 className="text-sm font-bold text-fg">Integrazioni & Credenziali Servizi</h3>
            <p className="text-xs text-fg-muted mt-0.5 leading-relaxed">
              Configura in sicurezza gli account esterni (posta IMAP per i briefing, GitHub per gli auto-repair, Home Assistant per la
              domotica). Le credenziali sensibili sono cifrate a riposo con crittografia simmetrica AES e non vengono mai esposte in chiaro.
            </p>
          </div>
        </div>
        <button
          onClick={actions.reload}
          disabled={actions.isLoading}
          className="p-2 text-fg-muted hover:text-fg hover:bg-panel-header/60 rounded-xl border border-border transition cursor-pointer shrink-0"
          title="Ricarica integrazioni"
        >
          <RefreshCw size={15} className={actions.isLoading ? 'animate-spin' : ''} />
        </button>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
        {mailboxIds.map((id) =>
          card(
            mailboxSpec(id, actions.integrations.find((i) => i.id === id)?.config?.imap_user),
            // L'unica card vuota resta: senza, non ci sarebbe dove scrivere la prima casella
            unsaved.includes(id) && mailboxIds.length > 1 ? () => setDrafts(unsaved.filter((other) => other !== id)) : undefined
          )
        )}
        {INTEGRATION_SPECS.map((spec) => card(spec))}

        <div className="p-5 rounded-2xl bg-panel border border-border flex flex-col justify-between stack-y-4 shadow-xs">
          <div className="stack-y-3">
            <div className="flex items-center gap-2.5 pb-3 border-b border-border/60">
              <div className="w-8 h-8 rounded-lg bg-amber-500/15 text-amber-300 border border-amber-500/30 flex items-center justify-center">
                <Shield size={16} />
              </div>
              <div>
                <h4 className="text-sm font-semibold text-fg">Policy di Sicurezza e Zero Auto-Send</h4>
                <span className="text-xs text-fg-muted">Garanzie operative del runtime</span>
              </div>
            </div>
            <ul className="stack-y-2 text-xs text-fg-muted">
              {GUARANTEES.map(([title, text]) => (
                <li key={title} className="flex items-start gap-2">
                  <Check size={14} className="text-emerald-400 shrink-0 mt-0.5" />
                  <span>
                    <strong>{title}</strong>: {text}
                  </span>
                </li>
              ))}
            </ul>
          </div>
        </div>
      </div>

      <button type="button" onClick={() => setDrafts([...unsaved, newMailboxId()])} className={touchButtonClass}>
        <Plus size={14} />
        Aggiungi una casella
      </button>
    </div>
  );
};
