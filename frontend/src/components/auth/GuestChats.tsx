import React, { useEffect, useRef } from 'react';
import { Trash2, X } from 'lucide-react';
import type { GuestChat } from '../../api/guest';
import { useConfirm } from '../../hooks/useConfirm';
import { useMediaQuery } from '../../hooks/useMediaQuery';
import { useModalFocus } from '../../hooks/useModalFocus';
import { relativeTime } from '../../utils/relativeTime';
import { ConfirmDialog } from '../ConfirmDialog';

const iconClass =
  'inline-flex shrink-0 items-center justify-center min-h-11 min-w-11 rounded-xl text-fg-muted hover:text-fg hover:bg-panel-hover cursor-pointer disabled:opacity-50 disabled:cursor-default';

interface GuestChatsProps {
  chats: GuestChat[];
  current: string | null;
  /** Mentre un turno lavora o una conversazione si apre: non se ne cambia né se ne elimina. */
  disabled: boolean;
  /** Il cassetto sul telefono; da `md` il pannello si vede sempre. */
  open: boolean;
  onClose: () => void;
  onOpen: (id: string) => void;
  onDelete: (id: string) => void;
}

/** Le conversazioni salvate: un pannello di lato da `md`, un cassetto sul telefono. */
export const GuestChats: React.FC<GuestChatsProps> = ({ chats, current, disabled, open, onClose, onOpen, onDelete }) => {
  const isDesktop = useMediaQuery('(min-width: 768px)', true);
  const drawer = useRef<HTMLDivElement>(null);
  const { confirm, dialog } = useConfirm();
  useModalFocus(drawer, { active: !isDesktop && open, onClose });

  // Passando a uno schermo largo il cassetto si chiude: tornando stretti non riappare aperto
  useEffect(() => {
    if (isDesktop && open) onClose();
  }, [isDesktop, open, onClose]);

  const remove = async (chat: GuestChat, title: string) => {
    if (await confirm({ message: `Eliminare la conversazione «${title}»?`, confirmLabel: 'Elimina' })) onDelete(chat.id);
  };

  const list = (
    <>
      <ConfirmDialog {...dialog} />
      {chats.length === 0 && <p className="p-2 text-xs text-fg-muted">Non c'è ancora nessuna conversazione salvata.</p>}
      <ul className="stack-y-1">
        {chats.map((chat) => {
          const title = chat.title || 'Senza titolo';
          const active = chat.id === current;
          return (
            <li key={chat.id} className={`flex items-center gap-1 rounded-xl border ${active ? 'border-accent bg-accent/10' : 'border-transparent'}`}>
              <button
                type="button"
                onClick={() => {
                  onOpen(chat.id);
                  onClose();
                }}
                disabled={disabled}
                aria-current={active ? 'true' : undefined}
                className="min-w-0 flex-1 min-h-11 px-2 py-1 rounded-xl text-left hover:bg-panel-hover cursor-pointer disabled:cursor-default"
              >
                <span className="block truncate text-xs text-fg">{title}</span>
                <span className="block text-xs text-fg-muted">{relativeTime(chat.updated_at)}</span>
              </button>
              <button
                type="button"
                onClick={() => remove(chat, title)}
                disabled={disabled}
                aria-label={`Elimina la conversazione «${title}»`}
                className={iconClass}
              >
                <Trash2 size={14} aria-hidden="true" />
              </button>
            </li>
          );
        })}
      </ul>
    </>
  );

  if (isDesktop) {
    return (
      <nav aria-label="Conversazioni salvate" className="w-64 shrink-0 overflow-y-auto border-r border-border p-2">
        <h2 className="px-2 pb-2 text-xs font-semibold text-fg-muted">Conversazioni salvate</h2>
        {list}
      </nav>
    );
  }
  if (!open) return null;
  return (
    <>
      <div onClick={onClose} className="fixed inset-0 z-40 bg-black/60" />
      <div
        ref={drawer}
        role="dialog"
        aria-modal="true"
        aria-label="Conversazioni salvate"
        className="fixed inset-y-0 left-0 z-50 flex w-[85vw] max-w-xs flex-col border-r border-border bg-bg pb-[env(safe-area-inset-bottom)] pt-[env(safe-area-inset-top)] shadow-2xl"
      >
        <div className="flex items-center justify-between gap-2 border-b border-border p-2">
          <h2 className="px-2 text-sm font-semibold text-fg">Conversazioni salvate</h2>
          <button type="button" onClick={onClose} aria-label="Chiudi" className={iconClass}>
            <X size={18} aria-hidden="true" />
          </button>
        </div>
        <div className="flex-1 overflow-y-auto p-2">{list}</div>
      </div>
    </>
  );
};
