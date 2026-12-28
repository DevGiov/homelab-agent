import React, { useId, useRef } from 'react';
import { createPortal } from 'react-dom';
import { Check, Copy } from 'lucide-react';
import type { NewKey } from '../../../api/auth';
import { useCopyFeedback } from '../../../hooks/useCopyFeedback';
import { useModalFocus } from '../../../hooks/useModalFocus';
import { touchButtonClass, touchPrimaryClass } from '../touchStyles';

/**
 * La chiave appena creata, mostrata una volta sola: vive nello stato di chi apre la finestra e sparisce chiudendola. Si
 * chiude solo col suo pulsante: un tocco fuori o Esc per sbaglio la perderebbero.
 */
export const NewKeyDialog: React.FC<{ issued: NewKey; onClose: () => void }> = ({ issued, onClose }) => {
  const titleId = useId();
  const dialogRef = useRef<HTMLDivElement>(null);
  const copyRef = useRef<HTMLButtonElement>(null);
  const { copied, copy } = useCopyFeedback();
  useModalFocus(dialogRef, { initialFocus: copyRef });

  return createPortal(
    <div className="fixed inset-0 z-[70] flex items-center justify-center p-4 bg-black/60 backdrop-blur-xs" onClick={(e) => e.stopPropagation()}>
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        className="w-full max-w-md max-h-full overflow-y-auto rounded-xl border border-border bg-panel p-4 shadow-xl stack-y-3 text-xs text-fg"
      >
        <h3 id={titleId} className="text-sm font-semibold [overflow-wrap:anywhere]">
          Chiave «{issued.key.name}»
        </h3>
        <p className="text-amber-300">Copiala adesso: non si potrà più leggere.</p>
        <code data-testid="access-key" className="block rounded-lg border border-border bg-bg/60 p-2.5 font-mono break-all select-all">
          {issued.value}
        </code>
        <button ref={copyRef} type="button" onClick={() => copy(issued.value)} className={`${touchButtonClass} w-full`}>
          {copied ? <Check size={14} aria-hidden="true" /> : <Copy size={14} aria-hidden="true" />}
          {copied ? 'Copiata' : 'Copia'}
        </button>
        <button type="button" onClick={onClose} className={`${touchPrimaryClass} w-full`}>
          Ho salvato la chiave
        </button>
      </div>
    </div>,
    document.body,
  );
};
