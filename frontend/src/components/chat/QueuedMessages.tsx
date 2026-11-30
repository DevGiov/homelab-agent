import React from 'react';
import { Clock, Image as ImageIcon, User, X } from 'lucide-react';
import type { QueuedMessage } from '../../hooks/useTurnQueue';

interface QueuedMessagesProps {
  messages: QueuedMessage[];
  onRemove: (queueId: string) => void;
}

/** Messaggi mandati mentre un turno lavora: bolle dell'utente in attesa, che partono una dopo l'altra. */
export const QueuedMessages: React.FC<QueuedMessagesProps> = ({ messages, onRemove }) => (
  <>
    {messages.map((msg) => (
      <div key={msg.queue_id} className="flex gap-2.5 sm:gap-3 max-w-3xl ml-auto flex-row-reverse" data-testid="queued-message">
        <div className="w-7 h-7 sm:w-8 sm:h-8 rounded-full flex items-center justify-center shrink-0 shadow-xs mt-0.5 bg-accent text-accent-contrast opacity-70">
          <User size={14} />
        </div>
        <div className="flex flex-col stack-y-1.5 min-w-0 max-w-[85vw] sm:max-w-xl">
          <div className="px-3.5 py-2.5 sm:px-4 sm:py-3 rounded-2xl rounded-tr-none text-xs sm:text-sm leading-relaxed sm:leading-5 [overflow-wrap:anywhere] glass-bubble-user text-userBubble-text shadow-md opacity-80">
            {msg.previews && msg.previews.length > 0 && (
              <div className="flex flex-wrap gap-2 mb-2">
                {msg.previews.map((img, idx) => (
                  <img key={idx} src={img} alt="" className="max-h-24 max-w-[140px] object-cover rounded-xl" />
                ))}
              </div>
            )}
            {!msg.previews && !!msg.images && (
              <div className="flex items-center gap-1 mb-1 text-xs">
                <ImageIcon size={12} /> {msg.images} {msg.images === 1 ? 'immagine' : 'immagini'}
              </div>
            )}
            <div className="whitespace-pre-wrap font-sans">{msg.task}</div>
          </div>
          <div className="flex items-center justify-end gap-2 text-xs text-fg-muted">
            <span className="inline-flex items-center gap-1">
              <Clock size={11} /> In coda
            </span>
            <button
              type="button"
              onClick={() => onRemove(msg.queue_id)}
              aria-label="Togli dalla coda"
              title="Togli dalla coda"
              className="p-1 rounded-sm text-fg-muted hover:text-rose-400 hover:bg-panel transition cursor-pointer"
            >
              <X size={13} />
            </button>
          </div>
        </div>
      </div>
    ))}
  </>
);
