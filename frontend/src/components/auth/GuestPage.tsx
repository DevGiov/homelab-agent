import React, { useCallback, useEffect, useRef, useState } from 'react';
import { History, Loader2, LogOut, MessageSquarePlus, Send, Square } from 'lucide-react';
import { logout } from '../../api/auth';
import { getGuest, GUEST_MAX_CHARS, type GuestStatus } from '../../api/guest';
import { useEnterKey } from '../../hooks/useEnterKey';
import { formatApiError } from '../../utils/error';
import { MarkdownRenderer } from '../MarkdownRenderer';
import { ThemeQuickSelector } from '../ThemeQuickSelector';
import { GuestChats } from './GuestChats';
import { GuestIntro } from './GuestIntro';
import { GuestRequests } from './GuestRequests';
import { GuestTelegram } from './GuestTelegram';
import { useGuestConversation } from './useGuestConversation';

const buttonClass =
  'inline-flex items-center justify-center gap-1.5 min-h-11 px-3 rounded-xl border border-border text-xs text-fg hover:bg-panel-hover cursor-pointer disabled:opacity-50 disabled:cursor-default';

/** La sola pagina di chi non è l'amministratore: chiama le route `/guest` e l'uscita, niente altro. */
export const GuestPage: React.FC = () => {
  const [status, setStatus] = useState<GuestStatus | null>(null);
  // I turni finiti: ciò che un turno può aver cambiato si rilegge
  const [turns, setTurns] = useState(0);
  const [drawer, setDrawer] = useState(false);
  const field = useRef<HTMLTextAreaElement>(null);
  const bottom = useRef<HTMLDivElement>(null);
  const keeps = (status?.keep_days ?? 0) > 0;

  const read = useCallback(async (onError: (message: string) => void) => {
    try {
      setStatus(await getGuest());
    } catch (err) {
      onError(formatApiError(err));
    }
  }, []);

  // Al ritorno sulla pagina: se non riesce resta ciò che c'era, senza avvisi
  const reread = useCallback(() => read(() => {}), [read]);

  const chat = useGuestConversation(keeps, () => {
    setTurns((n) => n + 1);
    read(chat.setNotice);
  });
  const { messages, busy, draft, setNotice } = chat;

  useEffect(() => {
    read(setNotice);
    field.current?.focus();
  }, [read, setNotice]);

  useEffect(() => {
    bottom.current?.scrollIntoView?.({ block: 'end' });
  }, [messages, chat.step]);

  const closeDrawer = useCallback(() => setDrawer(false), []);

  const restart = async () => {
    await chat.startNew();
    field.current?.focus();
  };

  const name = status?.assistant_name || 'Assistente';

  const enter = useEnterKey(() => void chat.send());

  return (
    <main className="flex h-dvh bg-bg text-fg font-sans">
      {keeps && (
        <GuestChats
          chats={chat.chats}
          current={chat.current}
          disabled={busy || chat.opening}
          open={drawer}
          onClose={closeDrawer}
          onOpen={chat.open}
          onDelete={chat.remove}
        />
      )}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="shrink-0 border-b border-border px-3 pt-[max(0.5rem,env(safe-area-inset-top))] pb-2">
          <div className="mx-auto w-full max-w-3xl flex flex-wrap items-center gap-2">
            <h1 className="min-w-0 flex-1 text-base font-semibold [overflow-wrap:anywhere]">{name}</h1>
            <ThemeQuickSelector />
            {keeps && (
              <button
                type="button"
                onClick={() => setDrawer(true)}
                aria-label="Conversazioni salvate"
                aria-expanded={drawer}
                title="Conversazioni salvate"
                className={`${buttonClass} md:hidden`}
              >
                <History size={14} aria-hidden="true" />
              </button>
            )}
            <button type="button" onClick={restart} aria-label="Nuova conversazione" title="Nuova conversazione" className={buttonClass}>
              <MessageSquarePlus size={14} aria-hidden="true" /> <span className="hidden sm:inline">Nuova conversazione</span>
            </button>
            <button type="button" onClick={() => chat.run(logout)} className={buttonClass}>
              <LogOut size={14} aria-hidden="true" /> Esci
            </button>
            {status && <GuestIntro status={status} />}
            {status?.telegram && <GuestTelegram telegram={status.telegram} reread={reread} />}
          </div>
        </header>

        <GuestRequests turns={turns} />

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
            {(busy || chat.opening) && (
              <p role="status" className="flex items-center gap-2 text-xs text-fg-muted">
                <Loader2 size={13} className="animate-spin" aria-hidden="true" />{' '}
                {busy ? (chat.step ?? 'Sto rispondendo...') : 'Apro la conversazione...'}
              </p>
            )}
            <div ref={bottom} />
          </div>
        </div>

        <footer className="shrink-0 border-t border-border px-3 pt-2 pb-[max(0.5rem,env(safe-area-inset-bottom))]">
          <div className="mx-auto w-full max-w-3xl stack-y-1">
            {chat.notice && (
              <p role="alert" className="text-xs text-rose-300 [overflow-wrap:anywhere]">
                {chat.notice}
              </p>
            )}
            <form
              onSubmit={(e) => {
                e.preventDefault();
                chat.send();
              }}
              className="flex items-end gap-2"
            >
              <textarea
                ref={field}
                aria-label="Messaggio"
                placeholder="Scrivi un messaggio"
                rows={2}
                maxLength={status?.max_input_chars ?? GUEST_MAX_CHARS}
                value={draft}
                onChange={(e) => chat.setDraft(e.target.value)}
                {...enter.field}
                className="min-w-0 flex-1 resize-none bg-input-bg border border-input-border rounded-xl px-3 py-2 text-base sm:text-sm text-fg focus:border-accent"
              />
              {busy ? (
                <button type="button" onClick={chat.stop} aria-label="Ferma" className={buttonClass}>
                  <Square size={14} aria-hidden="true" />
                </button>
              ) : (
                <button type="submit" disabled={!draft.trim() || chat.opening} aria-label="Invia" className={buttonClass}>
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
      </div>
    </main>
  );
};
