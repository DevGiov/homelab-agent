import React, { useId, useRef } from 'react';
import { createPortal } from 'react-dom';
import { Check, Copy } from 'lucide-react';
import { deviceAddresses, type IssuedKey } from '../../../api/devices';
import { useCopyFeedback } from '../../../hooks/useCopyFeedback';
import { useModalFocus } from '../../../hooks/useModalFocus';
import { touchButtonClass, touchPrimaryClass } from '../touchStyles';

/**
 * La chiave appena creata, mostrata una volta sola. Vive solo nello stato di chi apre la finestra e sparisce chiudendola:
 * mai in memoria del browser, nell'indirizzo o nei registri. Si chiude solo col suo pulsante: un tocco fuori o Esc per
 * sbaglio la perderebbero.
 */
export const KeyDialog: React.FC<{ issued: IssuedKey; onClose: () => void }> = ({ issued, onClose }) => {
  const titleId = useId();
  const dialogRef = useRef<HTMLDivElement>(null);
  const copyRef = useRef<HTMLButtonElement>(null);
  const { copied, copy } = useCopyFeedback();
  useModalFocus(dialogRef, { initialFocus: copyRef });
  const addresses = deviceAddresses();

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
          Chiave di «{issued.device.name}»
        </h3>
        <p className="text-amber-300">Copiala adesso e mettila nel dispositivo: non verrà mostrata di nuovo.</p>
        <code data-testid="device-key" className="block rounded-lg border border-border bg-bg/60 p-2.5 font-mono break-all select-all">
          {issued.key}
        </code>
        <button ref={copyRef} type="button" onClick={() => copy(issued.key)} className={`${touchButtonClass} w-full`}>
          {copied ? <Check size={14} aria-hidden="true" /> : <Copy size={14} aria-hidden="true" />}
          {copied ? 'Copiata' : 'Copia'}
        </button>
        <dl className="stack-y-2">
          <div>
            <dt className="text-fg-muted">Indirizzo per la chiamata a voce</dt>
            <dd className="font-mono break-all select-all">{addresses.call}</dd>
          </div>
          <div>
            <dt className="text-fg-muted">Indirizzo per i messaggi di testo</dt>
            <dd className="font-mono break-all select-all">{addresses.message}</dd>
          </div>
        </dl>
        <p className="text-fg-muted">Sono presi da come hai aperto l'app: il dispositivo deve poterli raggiungere.</p>
        <button type="button" onClick={onClose} className={`${touchPrimaryClass} w-full`}>
          Ho salvato la chiave
        </button>
      </div>
    </div>,
    document.body,
  );
};
