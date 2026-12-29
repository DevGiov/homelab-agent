import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Loader2, LogOut, MessageSquarePlus, Send, Square } from 'lucide-react';
import { logout } from '../../api/auth';
import { forgetGuestChat, getGuest, GUEST_MAX_CHARS, sendGuestMessage, stopGuest, type GuestEvent, type GuestStatus } from '../../api/guest';
import { formatApiError } from '../../utils/error';
import { MarkdownRenderer } from '../MarkdownRenderer';
import { ThemeQuickSelector } from '../ThemeQuickSelector';

interface Message {
  id: number;
  from: 'user' | 'assistant';
  text: string;
  error?: string;
}

const buttonClass =
  'inline-flex items-center justify-center gap-1.5 min-h-11 px-3 rounded-xl border border-border text-xs text-fg hover:bg-panel-hover cursor-pointer disabled:opacity-50 disabled:cursor-default';

/** La sola pagina di un ospite: chiama le route `/guest` e l'uscita, niente altro. */
export const GuestPage: React.FC = () => {
  const [status, setStatus] = useState<GuestStatus | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [draft, setDraft] = useState('');
  const [busy, setBusy] = useState(false);
  const [searching, setSearching] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const nextId = useRef(0);
  const abort = useRef<AbortController | null>(null);
  const field = useRef<HTMLTextAreaElement>(null);
  const bottom = useRef<HTMLDivElement>(null);

  const refresh = useCallback(async () => {
    try {
      setStatus(await getGuest());
    } catch (err) {
      setNotice(formatApiError(err));
    }
  }, []);

  useEffect(() => {
    refresh();
    field.current?.focus();
    return () => abort.current?.abort();
  }, [refresh]);

  useEffect(() => {
    bottom.current?.scrollIntoView?.({ block: 'end' });
  }, [messages, searching]);

  const send = async () => {
    const text = draft.trim();
    if (!text || busy) return;
    const question: Message = { id: ++nextId.current, from: 'user', text };
    const answer: Message = { id: ++nextId.current, from: 'assistant', text: '' };
    const change = (patch: (message: Message) => Partial<Message>) =>
      setMessages((all) => all.map((m) => (m.id === answer.id ? { ...m, ...patch(m) } : m)));
    const onEvent = (event: GuestEvent) => {
      if (event.type === 'step') return setSearching(true);
      setSearching(false);
      if (event.type === 'content') change((m) => ({ text: m.text + event.delta }));
      else if (event.type === 'content_reset') change(() => ({ text: '' }));
      else if (event.type === 'final') change(() => ({ text: event.response.response }));
      else change(() => ({ error: event.error }));
    };

    const controller = new AbortController();
    abort.current = controller;
    setBusy(true);
    setNotice(null);
    setDraft('');
    setMessages((all) => [...all, question, answer]);
    try {
      await sendGuestMessage(text, messages.length === 0, onEvent, controller.signal);
    } catch (err) {
      if (controller.signal.aborted) return;
      // Il turno non è partito (occupato, quota finita): il testo torna nel campo
      setMessages((all) => all.filter((m) => m.id !== question.id && m.id !== answer.id));
      setDraft(text);
      setNotice(formatApiError(err));
    } finally {
      setBusy(false);
      setSearching(false);
    }
    await refresh();
  };

  const run = async (action: () => Promise<void>) => {
    setNotice(null);
    try {
      await action();
    } catch (err) {
      setNotice(formatApiError(err));
    }
  };

  const restart = () =>
    run(async () => {
      abort.current?.abort();
      await forgetGuestChat();
      setMessages([]);
      field.current?.focus();
    });

  const name = status?.assistant_name || 'Assistente';

  return (
    <main className="flex flex-col h-dvh bg-bg text-fg font-sans">
      <header className="shrink-0 border-b border-border px-3 pt-[max(0.5rem,env(safe-area-inset-top))] pb-2">
        <div className="mx-auto w-full max-w-3xl flex flex-wrap items-center gap-2">
          <h1 className="min-w-0 flex-1 text-base font-semibold [overflow-wrap:anywhere]">{name}</h1>
          <ThemeQuickSelector />
          <button type="button" onClick={restart} aria-label="Nuova conversazione" title="Nuova conversazione" className={buttonClass}>
            <MessageSquarePlus size={14} aria-hidden="true" /> <span className="hidden sm:inline">Nuova conversazione</span>
          </button>
          <button type="button" onClick={() => run(logout)} className={buttonClass}>
            <LogOut size={14} aria-hidden="true" /> Esci
          </button>
          <p className="w-full text-xs text-fg-muted">
            Accesso di prova: può cercare sul web. La conversazione non si salva e si cancella quando esci.
          </p>
        </div>
      </header>

      <div className="flex-1 overflow-y-auto px-3 py-3">
        <div className="mx-auto w-full max-w-3xl stack-y-3" role="log" aria-label="Conversazione">
          {messages.map((m) =>
            m.from === 'user' ? (
              <div key={m.id} className="ml-auto w-fit max-w-[85%] rounded-2xl bg-panel border border-border px-3 py-2 text-sm whitespace-pre-wrap [overflow-wrap:anywhere]">
                {m.text}
              </div>
            ) : (
              <div key={m.id} className="min-w-0">
                {m.text && <MarkdownRenderer content={m.text} sandboxed />}
                {m.error && (
                  <p role="alert" className="text-xs text-rose-300 [overflow-wrap:anywhere]">
                    {m.error}
                  </p>
                )}
              </div>
            ),
          )}
          {busy && (
            <p role="status" className="flex items-center gap-2 text-xs text-fg-muted">
              <Loader2 size={13} className="animate-spin" aria-hidden="true" /> {searching ? 'Cerco sul web...' : 'Sto rispondendo...'}
            </p>
          )}
          <div ref={bottom} />
        </div>
      </div>

      <footer className="shrink-0 border-t border-border px-3 pt-2 pb-[max(0.5rem,env(safe-area-inset-bottom))]">
        <div className="mx-auto w-full max-w-3xl stack-y-1">
          {notice && (
            <p role="alert" className="text-xs text-rose-300 [overflow-wrap:anywhere]">
              {notice}
            </p>
          )}
          <form
            onSubmit={(e) => {
              e.preventDefault();
              send();
            }}
            className="flex items-end gap-2"
          >
            <textarea
              ref={field}
              aria-label="Messaggio"
              placeholder="Scrivi un messaggio"
              rows={2}
              maxLength={GUEST_MAX_CHARS}
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={(e) => {
                if (e.key !== 'Enter' || e.shiftKey || e.nativeEvent.isComposing) return;
                e.preventDefault();
                send();
              }}
              className="min-w-0 flex-1 resize-none bg-input-bg border border-input-border rounded-xl px-3 py-2 text-base sm:text-sm text-fg focus:border-accent"
            />
            {busy ? (
              <button type="button" onClick={() => run(stopGuest)} aria-label="Ferma" className={buttonClass}>
                <Square size={14} aria-hidden="true" />
              </button>
            ) : (
              <button type="submit" disabled={!draft.trim()} aria-label="Invia" className={buttonClass}>
                <Send size={14} aria-hidden="true" />
              </button>
            )}
          </form>
          {status && (
            <p className="text-xs text-fg-muted">
              Messaggi rimasti oggi: {status.turns_left} di {status.turns_per_day}
            </p>
          )}
        </div>
      </footer>
    </main>
  );
};
