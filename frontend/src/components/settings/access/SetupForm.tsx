import React, { useId, useState } from 'react';
import { AlertTriangle, Loader2 } from 'lucide-react';
import { NAME_MAX, PASSWORD_MAX, PASSWORD_MIN, setupLogin } from '../../../api/auth';
import { formatApiError } from '../../../utils/error';
import { isPlainHttp } from '../../../utils/plainHttp';
import { touchFieldClass, touchPrimaryClass } from '../touchStyles';

/** «Crea il tuo accesso»: il primo utente, con quello che cambia da quel momento. */
export const SetupForm: React.FC<{ onDone: () => void }> = ({ onDone }) => {
  const id = useId();
  const [name, setName] = useState('');
  const [password, setPassword] = useState('');
  const [repeat, setRepeat] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (busy) return;
    const problem = !name.trim()
      ? 'Serve un nome.'
      : password.length < PASSWORD_MIN
        ? `La password deve avere almeno ${PASSWORD_MIN} caratteri.`
        : password !== repeat
          ? 'Le due password non sono uguali.'
          : null;
    setError(problem);
    if (problem) return;
    setBusy(true);
    try {
      await setupLogin(name.trim(), password);
      onDone();
    } catch (err) {
      setError(formatApiError(err));
      setBusy(false);
    }
  };

  const field = (key: string, label: string, props: React.InputHTMLAttributes<HTMLInputElement>) => (
    <div className="stack-y-1">
      <label htmlFor={`${id}-${key}`} className="text-xs font-medium text-fg-muted">
        {label}
      </label>
      <input id={`${id}-${key}`} name={key} required className={touchFieldClass} {...props} />
    </div>
  );

  return (
    <form onSubmit={submit} noValidate className="stack-y-3">
      <h3 className="text-sm font-semibold text-fg">Crea il tuo accesso</h3>
      <p className="text-xs text-fg-muted leading-relaxed">
        Da quel momento ogni dispositivo della rete deve entrare con nome e password. Gli script che usano la chiave di adesso
        smettono di funzionare: serve una chiave con nome, da creare qui. Una password dimenticata si rimette da dentro il
        contenitore del backend con <code className="font-mono break-all">python -m app.users reset &lt;nome&gt;</code>.
      </p>
      {isPlainHttp() && (
        <p className="flex items-start gap-2 rounded-lg border border-amber-800/60 bg-amber-950/40 p-2.5 text-xs text-amber-300">
          <AlertTriangle size={14} className="shrink-0 mt-0.5" aria-hidden="true" />
          <span>Questa pagina è in http: la password viaggia non cifrata sulla rete locale. Meglio usare l'indirizzo https.</span>
        </p>
      )}
      {field('username', 'Nome', {
        type: 'text',
        autoComplete: 'username',
        autoCapitalize: 'none',
        autoCorrect: 'off',
        spellCheck: false,
        maxLength: NAME_MAX,
        value: name,
        onChange: (e) => setName(e.target.value),
      })}
      {field('new-password', `Password (almeno ${PASSWORD_MIN} caratteri)`, {
        type: 'password',
        autoComplete: 'new-password',
        maxLength: PASSWORD_MAX,
        value: password,
        onChange: (e) => setPassword(e.target.value),
      })}
      {field('repeat-password', 'Ripeti la password', {
        type: 'password',
        autoComplete: 'new-password',
        maxLength: PASSWORD_MAX,
        value: repeat,
        onChange: (e) => setRepeat(e.target.value),
      })}
      {error && (
        <p role="alert" className="text-xs text-rose-300 [overflow-wrap:anywhere]">
          {error}
        </p>
      )}
      <button type="submit" disabled={busy} className={`${touchPrimaryClass} w-full`}>
        {busy && <Loader2 size={14} className="animate-spin" aria-hidden="true" />}
        Crea l'accesso
      </button>
    </form>
  );
};
