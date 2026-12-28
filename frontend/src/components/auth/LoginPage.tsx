import React, { useEffect, useId, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Loader2, Lock } from 'lucide-react';
import { login, NAME_MAX, PASSWORD_MAX } from '../../api/auth';
import { useModalFocus } from '../../hooks/useModalFocus';
import { useRetryWait } from '../../hooks/useRetryWait';
import { formatApiError } from '../../utils/error';

const fieldClass = 'w-full min-h-11 bg-input-bg border border-input-border rounded-xl px-3 text-sm text-fg focus:border-accent';

/** La pagina di login, a tutto schermo sopra ogni altra cosa (anche le finestre aperte dell'app). */
export const LoginPage: React.FC<{ sessionEnded: boolean }> = ({ sessionEnded }) => {
  const id = useId();
  const coverRef = useRef<HTMLDivElement>(null);
  const nameRef = useRef<HTMLInputElement>(null);
  const passwordRef = useRef<HTMLInputElement>(null);
  const [name, setName] = useState('');
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const wait = useRetryWait();

  // Ciò che sta sotto non si tocca e non si legge; uscendo, il focus torna dov'era (la bozza che si stava scrivendo).
  // Prima di `useModalFocus`: in uscita si toglie `inert` prima di ridare il focus
  useEffect(() => {
    const opener = document.activeElement;
    const covered = [...document.body.children].filter((el) => el !== coverRef.current && !el.hasAttribute('inert'));
    covered.forEach((el) => el.setAttribute('inert', ''));
    return () => {
      covered.forEach((el) => el.removeAttribute('inert'));
      if (opener instanceof HTMLElement && opener !== document.body && opener.isConnected) opener.focus();
    };
  }, []);
  useModalFocus(coverRef, { initialFocus: nameRef });

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (busy || wait.waiting) return;
    setError(null);
    wait.clear();
    setBusy(true);
    try {
      await login(name.trim(), password);
    } catch (err) {
      if (!wait.take(err)) setError(formatApiError(err));
      passwordRef.current?.select();
    } finally {
      setBusy(false);
    }
  };

  const line = wait.message ?? error;

  return createPortal(
    <div
      ref={coverRef}
      role="dialog"
      aria-modal="true"
      aria-labelledby={`${id}-title`}
      className="fixed inset-0 z-[90] overflow-y-auto bg-bg text-fg"
    >
      {/* Sul telefono il modulo sta in alto e sotto resta spazio per scorrere: la tastiera di iOS copre la metà bassa */}
      <div className="min-h-full flex flex-col items-center justify-start sm:justify-center px-4 pt-[max(2rem,env(safe-area-inset-top))] pb-[50vh] sm:pb-4">
        <form onSubmit={submit} className="w-full max-w-sm stack-y-4 rounded-2xl border border-border bg-panel p-4 sm:p-5">
          <div className="stack-y-1">
            <h1 id={`${id}-title`} className="flex items-center gap-2 text-base font-semibold">
              <Lock size={16} className="text-accent-text" aria-hidden="true" /> Accedi
            </h1>
            {sessionEnded && <p className="text-xs text-fg-muted">La sessione è finita: entra di nuovo per continuare da dov'eri.</p>}
          </div>
          <div className="stack-y-1.5">
            <label htmlFor={`${id}-name`} className="text-xs font-medium text-fg-muted">
              Nome
            </label>
            <input
              ref={nameRef}
              id={`${id}-name`}
              name="username"
              type="text"
              autoComplete="username"
              autoCapitalize="none"
              autoCorrect="off"
              spellCheck={false}
              required
              maxLength={NAME_MAX}
              value={name}
              onChange={(e) => setName(e.target.value)}
              className={fieldClass}
            />
          </div>
          <div className="stack-y-1.5">
            <label htmlFor={`${id}-password`} className="text-xs font-medium text-fg-muted">
              Password
            </label>
            <input
              ref={passwordRef}
              id={`${id}-password`}
              name="password"
              type="password"
              autoComplete="current-password"
              required
              maxLength={PASSWORD_MAX}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className={fieldClass}
            />
          </div>
          {/* Durante l'attesa il lettore di schermo sente l'avviso una volta, non a ogni secondo */}
          {line && (
            <p role={wait.waiting ? undefined : 'alert'} data-testid="login-error" className="text-xs text-rose-300 [overflow-wrap:anywhere]">
              {line}
            </p>
          )}
          {wait.waiting && (
            <p role="alert" className="sr-only">
              Aspetta prima di riprovare.
            </p>
          )}
          <button
            type="submit"
            disabled={busy || wait.waiting}
            className="w-full min-h-11 inline-flex items-center justify-center gap-2 rounded-xl bg-accent hover:bg-accent-hover text-accent-contrast text-sm font-semibold cursor-pointer disabled:opacity-40 disabled:cursor-default"
          >
            {busy && <Loader2 size={14} className="animate-spin" aria-hidden="true" />}
            Entra
          </button>
        </form>
      </div>
    </div>,
    document.body,
  );
};
