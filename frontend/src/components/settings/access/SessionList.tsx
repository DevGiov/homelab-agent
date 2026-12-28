import React, { useCallback, useEffect, useState } from 'react';
import { closeOtherSessions, closeSession, listSessions, type Session } from '../../../api/auth';
import type { Notify } from '../../../hooks/useFeedback';
import { clientName } from '../../../utils/clientName';
import { formatApiError } from '../../../utils/error';
import { relativeTime } from '../../../utils/relativeTime';
import { touchButtonClass } from '../touchStyles';

/** I browser entrati e non ancora usciti. */
export const SessionList: React.FC<{ revision: number; notify: Notify }> = ({ revision, notify }) => {
  const [sessions, setSessions] = useState<Session[] | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      setSessions(await listSessions());
    } catch (err) {
      notify('error', `Sessioni non caricate: ${formatApiError(err)}`);
    }
  }, [notify]);

  useEffect(() => {
    load();
  }, [load, revision]);

  const close = async (action: () => Promise<void>, success: string) => {
    setBusy(true);
    try {
      await action();
      notify('success', success);
    } catch (err) {
      notify('error', formatApiError(err));
    } finally {
      await load();
      setBusy(false);
    }
  };

  return (
    <section aria-label="Sessioni aperte" className="stack-y-2">
      <h3 className="text-xs font-semibold text-fg">Sessioni aperte</h3>
      <ul className="stack-y-2">
        {sessions?.map((session) => {
          const name = clientName(session.client);
          return (
            <li key={session.id} data-testid={`session-${session.id}`} className="flex items-center justify-between gap-3 rounded-xl border border-border bg-panel/60 p-3">
              <div className="min-w-0 text-xs">
                <p className="font-semibold text-fg [overflow-wrap:anywhere]" title={session.client}>
                  {name}
                </p>
                <p className="text-fg-muted">Usata {relativeTime(session.last_used_at)}</p>
              </div>
              {session.current ? (
                <span className="shrink-0 rounded-lg border border-border px-2 py-1 text-xs text-fg-muted">questa</span>
              ) : (
                <button
                  type="button"
                  onClick={() => close(() => closeSession(session.id), 'Sessione chiusa.')}
                  disabled={busy}
                  aria-label={`Chiudi ${name}`}
                  className={`${touchButtonClass} shrink-0`}
                >
                  Chiudi
                </button>
              )}
            </li>
          );
        })}
      </ul>
      {sessions?.some((s) => !s.current) && (
        <button type="button" onClick={() => close(closeOtherSessions, 'Le altre sessioni sono chiuse.')} disabled={busy} className={touchButtonClass}>
          Chiudi tutte le altre
        </button>
      )}
    </section>
  );
};
