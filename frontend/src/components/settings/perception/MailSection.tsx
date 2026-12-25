import React, { useCallback, useEffect, useId, useState } from 'react';
import { listMailboxes, type Mailbox } from '../../../api/perception';
import { formatApiError } from '../../../utils/error';
import { touchButtonClass } from '../touchStyles';
import { MailboxCard } from './MailboxCard';

interface MailSectionProps {
  listening: boolean;
  onOpenAutomations: () => void;
}

/** «Posta»: le caselle da cui nascono proposte. Si aggiungono in Automazioni, qui si accendono. */
export const MailSection: React.FC<MailSectionProps> = ({ listening, onOpenAutomations }) => {
  const id = useId();
  const [mailboxes, setMailboxes] = useState<Mailbox[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setError(null);
    try {
      setMailboxes(await listMailboxes());
    } catch (err) {
      setError(formatApiError(err));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const replace = (next: Mailbox) =>
    setMailboxes((current) => current?.map((m) => (m.integration_id === next.integration_id ? next : m)) ?? null);

  return (
    <section className="stack-y-2" aria-labelledby={`${id}-mail`}>
      <h3 id={`${id}-mail`} className="text-xs font-semibold text-fg">Posta</h3>
      <p className="text-xs text-fg-muted leading-relaxed">
        La posta nuova delle caselle accese la legge solo il modello locale, senza segnarla come letta: ne nascono proposte, e
        niente viene risposto o spostato. La posta di prima dell'accensione non si legge.
        {!listening && ' Con l’ascolto spento non si legge niente.'}
      </p>

      {error && (
        <div role="alert" className="rounded-lg border border-rose-800/60 bg-rose-950/40 p-2.5 text-xs text-rose-300 stack-y-2">
          <p className="[overflow-wrap:anywhere]">Posta non caricata: {error}</p>
          <button type="button" onClick={load} className={touchButtonClass}>
            Riprova
          </button>
        </div>
      )}

      {mailboxes?.length === 0 && (
        <div className="stack-y-2">
          <p className="text-xs text-fg-muted">Nessuna casella: si aggiunge in Automazioni, scheda «Integrazioni».</p>
          <button type="button" onClick={onOpenAutomations} className={touchButtonClass}>
            Apri Automazioni
          </button>
        </div>
      )}

      {mailboxes && mailboxes.length > 0 && (
        <ul className="stack-y-2">
          {mailboxes.map((mailbox) => (
            <MailboxCard key={mailbox.integration_id} mailbox={mailbox} listening={listening} onChanged={replace} />
          ))}
        </ul>
      )}
    </section>
  );
};
