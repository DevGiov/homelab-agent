import React, { useState } from 'react';
import { AlertTriangle, Check, X } from 'lucide-react';
import { errorCode } from '../../api/http';
import { decideUserRequest, REQUEST_STATUS_LABELS, type UserRequest } from '../../api/userRequests';
import type { Notify } from '../../hooks/useFeedback';
import type { useUserRequests } from '../../hooks/useUserRequests';
import { STATUS_BUTTON } from '../../theme/statusFill';
import { formatApiError } from '../../utils/error';

const when = (iso: string) => new Date(iso).toLocaleString('it-IT', { dateStyle: 'short', timeStyle: 'short' });

interface EntryProps {
  request: UserRequest;
  busy: boolean;
  onDecide: (decision: 'approve' | 'deny') => void;
}

/** Una richiesta. Tutto ciò che viene dall'utente è testo semplice: mai Markdown, mai HTML. */
const Entry: React.FC<EntryProps> = ({ request, busy, onDecide }) => {
  const pending = request.status === 'pending';
  return (
    <li
      data-testid={`user-request-${request.id}`}
      className={`p-3 rounded-xl bg-panel border stack-y-2 ${pending ? 'border-amber-500/40' : 'border-border'}`}
    >
      <div className="stack-y-1">
        <p className="text-xs text-fg-muted [overflow-wrap:anywhere]">
          Chiede <strong className="text-fg">{request.user_name}</strong> · ruolo «{request.role_label}» · {when(request.created_at)}
        </p>
        <p className="text-xs font-bold text-fg [overflow-wrap:anywhere]">{request.question}</p>
      </div>
      {request.detail && (
        <div className="stack-y-1">
          <p className="text-xs text-fg-muted [overflow-wrap:anywhere]">Testo che viene da {request.user_name}:</p>
          {/* Intero, che scorre: si raggiunge anche con la tastiera */}
          <p
            tabIndex={0}
            role="group"
            aria-label={`Testo che viene da ${request.user_name}`}
            className="max-h-48 overflow-y-auto rounded-lg border border-border bg-bg/60 p-2 text-xs text-fg whitespace-pre-wrap [overflow-wrap:anywhere]"
          >
            {request.detail}
          </p>
        </div>
      )}
      <p className="text-xs text-fg-muted [overflow-wrap:anywhere]">
        Strumento: <span className="font-mono">{request.tool}</span>
      </p>
      {request.warning && (
        <p className="flex items-start gap-2 rounded-lg border border-amber-500/40 bg-amber-500/10 p-2 text-xs font-semibold text-amber-300 [overflow-wrap:anywhere]">
          <AlertTriangle size={14} className="shrink-0 mt-0.5" aria-hidden="true" />
          <span className="min-w-0 whitespace-pre-wrap">
            <span className="sr-only">Attenzione: </span>
            {request.warning}
          </span>
        </p>
      )}
      {pending ? (
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="text-xs text-fg-muted">Scade il {when(request.expires_at)}</span>
          <div className="flex gap-2">
            <button
              type="button"
              onClick={() => onDecide('approve')}
              disabled={busy}
              className={`min-h-10 px-3 ${STATUS_BUTTON.success} rounded-lg text-xs font-medium inline-flex items-center gap-1 cursor-pointer disabled:opacity-50`}
            >
              <Check size={14} aria-hidden="true" /> Approva
            </button>
            <button
              type="button"
              onClick={() => onDecide('deny')}
              disabled={busy}
              className={`min-h-10 px-3 ${STATUS_BUTTON.danger} rounded-lg text-xs font-medium inline-flex items-center gap-1 cursor-pointer disabled:opacity-50`}
            >
              <X size={14} aria-hidden="true" /> Rifiuta
            </button>
          </div>
        </div>
      ) : (
        <p className="text-xs text-fg [overflow-wrap:anywhere]">
          <strong>{REQUEST_STATUS_LABELS[request.status] ?? request.status}</strong>
          {request.outcome ? ` — ${request.outcome}` : ''}
        </p>
      )}
    </li>
  );
};

/** «Richieste degli utenti», nella pagina delle approvazioni. */
export const UserRequests: React.FC<{ state: ReturnType<typeof useUserRequests>; notify: Notify }> = ({ state, notify }) => {
  const [busy, setBusy] = useState<ReadonlySet<string>>(new Set());

  if (!state.available) return null;

  const decide = async (request: UserRequest, decision: 'approve' | 'deny') => {
    setBusy((ids) => new Set(ids).add(request.id));
    try {
      const { request: done } = await decideUserRequest(request.id, decision);
      const label = REQUEST_STATUS_LABELS[done.status] ?? done.status;
      notify(done.status === 'failed' ? 'error' : 'success', `${label}${done.outcome ? `: ${done.outcome}` : ''}`);
    } catch (err) {
      if (errorCode(err) === 'closed') notify('error', 'Questa richiesta non è più in attesa: è scaduta o è già stata decisa.');
      else notify('error', errorCode(err) === 'not_found' ? "Questa richiesta non c'è più." : formatApiError(err));
    }
    // Anche dopo un errore: l'elenco dice com'è finita
    await state.reload();
    setBusy((ids) => new Set([...ids].filter((id) => id !== request.id)));
  };

  return (
    <section aria-label="Richieste degli utenti" className="stack-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-xs font-semibold text-fg-muted uppercase tracking-wider">Richieste degli utenti</h3>
        <button
          type="button"
          onClick={() => state.setAll(!state.all)}
          aria-pressed={state.all}
          className="min-h-10 md:min-h-0 px-2.5 py-1 text-xs text-fg-muted hover:text-fg bg-panel border border-border rounded-lg cursor-pointer aria-pressed:border-accent aria-pressed:text-fg"
        >
          Mostra anche le chiuse
        </button>
      </div>
      {state.requests.length === 0 ? (
        <p className="text-xs text-fg-muted">{state.all ? 'Nessuna richiesta.' : 'Nessuna richiesta in attesa.'}</p>
      ) : (
        <ul className="stack-y-3">
          {state.requests.map((request) => (
            <Entry key={request.id} request={request} busy={busy.has(request.id)} onDecide={(d) => decide(request, d)} />
          ))}
        </ul>
      )}
    </section>
  );
};
