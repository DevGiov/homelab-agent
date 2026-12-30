import React, { useEffect, useId, useRef, useState } from 'react';
import { Check, Copy, ExternalLink, Send, Unlink, X } from 'lucide-react';
import { createTelegramCode, unlinkTelegram, type GuestTelegramStatus, type TelegramCode } from '../../api/guest';
import { errorCode } from '../../api/http';
import { useConfirm } from '../../hooks/useConfirm';
import { useCopyFeedback } from '../../hooks/useCopyFeedback';
import { formatApiError } from '../../utils/error';
import { ConfirmDialog } from '../ConfirmDialog';

const buttonClass =
  'inline-flex items-center justify-center gap-1.5 min-h-11 px-3 rounded-xl border border-border text-xs text-fg hover:bg-panel-hover cursor-pointer disabled:opacity-50 disabled:cursor-default';

const UNAVAILABLE = 'Telegram ora non è disponibile.';

const refusal = (err: unknown) => {
  if (errorCode(err) === 'not_allowed') return 'Il tuo ruolo non permette di usare Telegram.';
  if (errorCode(err) === 'no_telegram') return UNAVAILABLE;
  return formatApiError(err);
};

const time = (iso: string) => new Date(iso).toLocaleTimeString('it-IT', { hour: '2-digit', minute: '2-digit' });

interface GuestTelegramProps {
  telegram: GuestTelegramStatus;
  /** Rilegge lo stato della pagina: il collegamento si fa su Telegram, qui lo si scopre tornando. */
  reread: () => Promise<void>;
}

/**
 * Il collegamento del Telegram di un utente (docs/users/U5_TELEGRAM_CONTRACT.md, 2 e 6). Il codice sta solo nello stato di
 * questo componente finché il riquadro è aperto: mai nella memoria del browser, nell'indirizzo o nella console.
 */
export const GuestTelegram: React.FC<GuestTelegramProps> = ({ telegram: { allowed, linked, available }, reread }) => {
  const id = useId();
  const [issued, setIssued] = useState<TelegramCode | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const opener = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLElement>(null);
  const { confirm, dialog } = useConfirm();
  const { copied, copy } = useCopyFeedback();
  const offered = allowed && !linked && available;

  useEffect(() => {
    const back = () => {
      if (document.visibilityState !== 'hidden') reread();
    };
    window.addEventListener('focus', back);
    document.addEventListener('visibilitychange', back);
    return () => {
      window.removeEventListener('focus', back);
      document.removeEventListener('visibilitychange', back);
    };
  }, [reread]);

  // Collegato, o non più collegabile: il codice si butta, anche se è arrivato dopo
  useEffect(() => {
    if (!offered && issued) setIssued(null);
  }, [offered, issued]);

  useEffect(() => {
    if (linked) setProblem(null);
  }, [linked]);

  useEffect(() => {
    if (issued) panel.current?.focus();
  }, [issued]);

  const close = () => {
    setIssued(null);
    opener.current?.focus();
  };

  const ask = async () => {
    setBusy(true);
    setProblem(null);
    try {
      setIssued(await createTelegramCode());
    } catch (err) {
      setProblem(refusal(err));
      await reread();
    } finally {
      setBusy(false);
    }
  };

  const unlink = async () => {
    const confirmed = await confirm({
      message: "Scollegare Telegram? Non potrai più parlare con l'assistente da lì.",
      confirmLabel: 'Scollega',
    });
    if (!confirmed) return;
    setBusy(true);
    setProblem(null);
    try {
      await unlinkTelegram();
    } catch (err) {
      setProblem(refusal(err));
    }
    await reread();
    setBusy(false);
  };

  const unavailable = allowed && !linked && !available;
  const command = issued && `/start ${issued.code}`;

  return (
    <div className="w-full stack-y-1.5 empty:hidden">
      <ConfirmDialog {...dialog} />
      {allowed && linked && (
        <div className="flex flex-wrap items-center gap-2">
          <p role="status" className="text-xs text-fg-muted">
            Telegram collegato
          </p>
          <button type="button" onClick={unlink} disabled={busy} className={buttonClass}>
            <Unlink size={14} aria-hidden="true" /> Scollega
          </button>
        </div>
      )}
      {offered && (
        <button
          ref={opener}
          type="button"
          onClick={issued ? close : ask}
          disabled={busy}
          aria-expanded={issued !== null}
          className={buttonClass}
        >
          <Send size={14} aria-hidden="true" /> Collega Telegram
        </button>
      )}
      {unavailable && <p className="text-xs text-fg-muted">{UNAVAILABLE}</p>}
      {problem && !(unavailable && problem === UNAVAILABLE) && (
        <p role="alert" className="text-xs text-rose-300 [overflow-wrap:anywhere]">
          {problem}
        </p>
      )}
      {offered && issued && (
        <section
          ref={panel}
          tabIndex={-1}
          aria-labelledby={`${id}-title`}
          onKeyDown={(e) => {
            if (e.key === 'Escape') close();
          }}
          className="max-h-[45dvh] overflow-y-auto rounded-xl border border-border bg-panel p-3 stack-y-2 text-xs text-fg"
        >
          <div className="flex items-center justify-between gap-2">
            <h2 id={`${id}-title`} className="text-sm font-semibold">
              Collega Telegram
            </h2>
            <button type="button" onClick={close} aria-label="Chiudi" className={`${buttonClass} min-w-11`}>
              <X size={16} aria-hidden="true" />
            </button>
          </div>
          {issued.link && (
            <a href={issued.link} target="_blank" rel="noopener noreferrer" className={`${buttonClass} w-full`}>
              <ExternalLink size={14} aria-hidden="true" /> Apri Telegram
            </a>
          )}
          <p className="text-fg-muted">
            {issued.link ? 'Se il link non funziona, manda questo messaggio al bot:' : 'Manda questo messaggio al bot su Telegram:'}
          </p>
          <code className="block rounded-lg border border-border bg-bg/60 p-2.5 font-mono break-all select-all">{command}</code>
          <button type="button" onClick={() => command && copy(command)} className={`${buttonClass} w-full`}>
            {copied ? <Check size={14} aria-hidden="true" /> : <Copy size={14} aria-hidden="true" />}
            {copied ? 'Copiato' : 'Copia'}
          </button>
          <p className="text-fg-muted">Vale una volta sola, fino alle {time(issued.expires_at)}.</p>
        </section>
      )}
    </div>
  );
};
