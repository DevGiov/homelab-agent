import React, { useCallback, useEffect, useState } from 'react';
import { ChevronRight } from 'lucide-react';
import { listGuestRequests, type GuestRequest } from '../../api/guest';
import { REQUEST_STATUS_LABELS } from '../../api/userRequests';
import { relativeTime } from '../../utils/relativeTime';

/** «Le tue richieste» all'amministratore, se ce ne sono. Si rileggono a ogni turno finito (`turns`) e al ritorno sulla pagina. */
export const GuestRequests: React.FC<{ turns: number }> = ({ turns }) => {
  const [requests, setRequests] = useState<GuestRequest[]>([]);
  const [open, setOpen] = useState(true);

  // Se non riesce resta l'elenco di prima
  const load = useCallback(() => {
    listGuestRequests().then(setRequests, () => {});
  }, []);

  useEffect(() => {
    load();
  }, [load, turns]);

  useEffect(() => {
    window.addEventListener('focus', load);
    return () => window.removeEventListener('focus', load);
  }, [load]);

  if (requests.length === 0) return null;
  return (
    <section aria-label="Le tue richieste" className="shrink-0 border-b border-border px-3">
      <div className="mx-auto w-full max-w-3xl">
        <button
          type="button"
          onClick={() => setOpen(!open)}
          aria-expanded={open}
          className="flex w-full min-h-11 items-center gap-1.5 text-xs font-semibold text-fg cursor-pointer"
        >
          <ChevronRight size={14} aria-hidden="true" className={open ? 'rotate-90' : ''} /> Le tue richieste ({requests.length})
        </button>
        {open && (
          <ul className="max-h-[30dvh] overflow-y-auto pb-2 stack-y-1.5">
            {requests.map((request) => (
              <li key={request.id} className="rounded-lg border border-border bg-panel/60 px-2 py-1.5 text-xs">
                <p className="text-fg [overflow-wrap:anywhere]">{request.question}</p>
                <p className="text-fg-muted [overflow-wrap:anywhere]">
                  <strong className="text-fg">{REQUEST_STATUS_LABELS[request.status] ?? request.status}</strong>
                  {request.outcome ? ` — ${request.outcome}` : ''} · {relativeTime(request.created_at)}
                </p>
              </li>
            ))}
          </ul>
        )}
      </div>
    </section>
  );
};
