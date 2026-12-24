import React, { useRef } from 'react';
import { createPortal } from 'react-dom';
import { AlertTriangle } from 'lucide-react';
import { useModalFocus } from '../hooks/useModalFocus';
import { STATUS_BUTTON } from '../theme/statusFill';

export interface ConfirmRequest {
  /** Una riga in evidenza sopra il messaggio, se serve. */
  title?: string;
  message: string;
  /** Testo del pulsante di conferma (default "Elimina"). */
  confirmLabel?: string;
  /** Una seconda scelta, fra Annulla e la conferma (serve `onExtra`). */
  extraLabel?: string;
}

interface ConfirmDialogProps {
  request: ConfirmRequest | null;
  onAnswer: (confirmed: boolean) => void;
  onExtra?: () => void;
}

/**
 * Conferma di un'azione distruttiva dentro l'app: il `confirm()` nativo può essere soppresso dal browser senza avvisi.
 * All'apertura il focus va su Annulla: un Invio dato di slancio, o già premuto, non deve eliminare nulla.
 * Va nel `body` sopra ogni altra finestra: aperta da una modale (impostazioni, evento) resterebbe chiusa nel suo pannello,
 * che col tema vetro (`backdrop-filter`) fa da riferimento alle `fixed`. Il clic sul fondo non risale alla modale sotto.
 */
export const ConfirmDialog: React.FC<ConfirmDialogProps> = ({ request, onAnswer, onExtra }) => {
  const dialogRef = useRef<HTMLDivElement>(null);
  const cancelRef = useRef<HTMLButtonElement>(null);
  useModalFocus(dialogRef, { active: request !== null, onClose: () => onAnswer(false), initialFocus: cancelRef });

  if (!request) return null;
  return createPortal(
    <div
      className="fixed inset-0 z-[70] flex items-center justify-center p-4 bg-black/60 backdrop-blur-xs"
      onClick={(e) => {
        e.stopPropagation();
        onAnswer(false);
      }}
    >
      <div
        ref={dialogRef}
        role="alertdialog"
        aria-modal="true"
        aria-label="Conferma"
        className="w-full max-w-sm max-h-full overflow-y-auto rounded-xl border border-border bg-panel p-4 shadow-xl stack-y-3"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start gap-2.5">
          <AlertTriangle size={16} className="text-rose-400 shrink-0 mt-0.5" />
          <div className="stack-y-1">
            {request.title && <p className="text-xs font-semibold text-fg [overflow-wrap:anywhere]">{request.title}</p>}
            <p className="text-xs text-fg leading-relaxed whitespace-pre-line [overflow-wrap:anywhere]">{request.message}</p>
          </div>
        </div>
        <div className="flex flex-wrap justify-end gap-1.5">
          <button ref={cancelRef} type="button" onClick={() => onAnswer(false)} className="px-3 py-1.5 rounded-lg text-xs text-fg-muted hover:text-fg hover:bg-panel-hover cursor-pointer">
            Annulla
          </button>
          {request.extraLabel && onExtra && (
            <button type="button" onClick={onExtra} className="px-3 py-1.5 rounded-lg border border-border text-xs font-semibold text-fg hover:bg-panel-hover cursor-pointer">
              {request.extraLabel}
            </button>
          )}
          <button type="button" onClick={() => onAnswer(true)} className={`px-3 py-1.5 rounded-lg ${STATUS_BUTTON.danger} text-xs font-semibold cursor-pointer`}>
            {request.confirmLabel ?? 'Elimina'}
          </button>
        </div>
      </div>
    </div>,
    document.body,
  );
};
