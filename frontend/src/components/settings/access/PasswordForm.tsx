import React, { useId, useState } from 'react';
import { changePassword, PASSWORD_MAX, PASSWORD_MIN } from '../../../api/auth';
import { errorCode } from '../../../api/http';
import { useRetryWait } from '../../../hooks/useRetryWait';
import { formatApiError } from '../../../utils/error';
import { touchButtonClass, touchFieldClass } from '../touchStyles';

interface PasswordFormProps {
  userName: string;
  /** C'è almeno una chiave con nome: si può scegliere di revocarle insieme. */
  hasKeys: boolean;
  onChanged: (keysRevoked: boolean) => void;
}

/** Cambio della password; chiude le altre sessioni. */
export const PasswordForm: React.FC<PasswordFormProps> = ({ userName, hasKeys, onChanged }) => {
  const id = useId();
  const [current, setCurrent] = useState('');
  const [next, setNext] = useState('');
  const [repeat, setRepeat] = useState('');
  const [revoke, setRevoke] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const wait = useRetryWait();

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (busy || wait.waiting) return;
    wait.clear();
    const problem = !current
      ? 'Serve la password di adesso.'
      : next.length < PASSWORD_MIN
        ? `La password nuova deve avere almeno ${PASSWORD_MIN} caratteri.`
        : next !== repeat
          ? 'Le due password nuove non sono uguali.'
          : null;
    setError(problem);
    if (problem) return;
    setBusy(true);
    const revokeKeys = hasKeys && revoke;
    try {
      await changePassword(current, next, revokeKeys);
      setCurrent('');
      setNext('');
      setRepeat('');
      setRevoke(false);
      onChanged(revokeKeys);
    } catch (err) {
      if (!wait.take(err)) setError(errorCode(err) === 'wrong_credentials' ? 'La password di adesso è sbagliata.' : formatApiError(err));
    } finally {
      setBusy(false);
    }
  };

  const field = (key: string, label: string, autoComplete: string, value: string, change: (v: string) => void) => (
    <div className="stack-y-1">
      <label htmlFor={`${id}-${key}`} className="text-xs font-medium text-fg-muted">
        {label}
      </label>
      <input
        id={`${id}-${key}`}
        name={key}
        type="password"
        autoComplete={autoComplete}
        maxLength={PASSWORD_MAX}
        value={value}
        onChange={(e) => change(e.target.value)}
        className={touchFieldClass}
      />
    </div>
  );

  const line = wait.message ?? error;

  return (
    <form onSubmit={submit} className="rounded-xl border border-border bg-panel/60 p-3 stack-y-2">
      <h3 className="text-xs font-semibold text-fg">Cambia password</h3>
      {/* Dice al gestore delle password quale voce aggiornare */}
      <input type="text" name="username" autoComplete="username" value={userName} readOnly tabIndex={-1} aria-hidden="true" className="hidden" />
      {field('current-password', 'Password di adesso', 'current-password', current, setCurrent)}
      {field('new-password', `Password nuova (almeno ${PASSWORD_MIN} caratteri)`, 'new-password', next, setNext)}
      {field('repeat-password', 'Ripeti la password nuova', 'new-password', repeat, setRepeat)}
      {hasKeys && (
        <label className="flex items-center gap-2 min-h-10 text-xs text-fg cursor-pointer">
          <input type="checkbox" checked={revoke} onChange={(e) => setRevoke(e.target.checked)} className="w-4 h-4 shrink-0 accent-accent" />
          Revoca anche le chiavi degli script
        </label>
      )}
      {line && (
        <p role={wait.waiting ? undefined : 'alert'} data-testid="password-error" className="text-xs text-rose-300 [overflow-wrap:anywhere]">
          {line}
        </p>
      )}
      <button type="submit" disabled={busy || wait.waiting} className={touchButtonClass}>
        Cambia la password
      </button>
    </form>
  );
};
