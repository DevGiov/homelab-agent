import React, { useCallback, useEffect, useId, useState } from 'react';
import { KeyRound, Trash2, UserPlus } from 'lucide-react';
import { createGuest, deleteGuest, listUsers, NAME_MAX, PASSWORD_MAX, PASSWORD_MIN, setGuestPassword, type Account } from '../../../api/auth';
import { useConfirm } from '../../../hooks/useConfirm';
import type { Notify } from '../../../hooks/useFeedback';
import { formatApiError } from '../../../utils/error';
import { relativeTime } from '../../../utils/relativeTime';
import { ConfirmDialog } from '../../ConfirmDialog';
import { touchButtonClass, touchFieldClass, touchPrimaryClass } from '../touchStyles';

/** Le durate proposte, in giorni; la prima è quella scelta all'apertura. */
const DURATIONS = [
  { value: '1', label: '1 giorno' },
  { value: '7', label: '7 giorni' },
  { value: '30', label: '30 giorni' },
  { value: '', label: 'Senza scadenza' },
];

function until(guest: Account): string {
  if (!guest.expires_at) return 'Senza scadenza';
  if (guest.expired) return 'Scaduto';
  return `Scade il ${new Date(guest.expires_at).toLocaleString('it-IT', { dateStyle: 'short', timeStyle: 'short' })}`;
}

const tooShort = `La password deve avere almeno ${PASSWORD_MIN} caratteri.`;

/** Gli ospiti: chi può entrare a provare l'assistente, con la sola ricerca web. */
export const GuestList: React.FC<{ notify: Notify }> = ({ notify }) => {
  const id = useId();
  const [guests, setGuests] = useState<Account[] | null>(null);
  const [name, setName] = useState('');
  const [password, setPassword] = useState('');
  const [days, setDays] = useState(DURATIONS[0].value);
  // Di chi si sta cambiando la password, e quella nuova
  const [changing, setChanging] = useState<{ id: string; password: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const { confirm, dialog } = useConfirm();

  const load = useCallback(async () => {
    try {
      setGuests((await listUsers()).filter((user) => user.role === 'guest'));
    } catch (err) {
      notify('error', `Ospiti non caricati: ${formatApiError(err)}`);
    }
  }, [notify]);

  useEffect(() => {
    load();
  }, [load]);

  const run = async (action: () => Promise<void>) => {
    setBusy(true);
    try {
      await action();
    } catch (err) {
      notify('error', formatApiError(err));
    } finally {
      await load();
      setBusy(false);
    }
  };

  const add = (e: React.FormEvent) => {
    e.preventDefault();
    if (busy || !name.trim()) return;
    if (password.length < PASSWORD_MIN) return notify('error', tooShort);
    run(async () => {
      await createGuest(name.trim(), password, days ? Number(days) : null);
      setName('');
      setPassword('');
      notify('success', 'Ospite aggiunto.');
    });
  };

  const change = (e: React.FormEvent) => {
    e.preventDefault();
    if (busy || !changing) return;
    if (changing.password.length < PASSWORD_MIN) return notify('error', tooShort);
    run(async () => {
      await setGuestPassword(changing.id, changing.password);
      setChanging(null);
      notify('success', 'Password cambiata: le sue sessioni sono chiuse.');
    });
  };

  const remove = async (guest: Account) => {
    const confirmed = await confirm({ message: `Eliminare «${guest.name}»? Non potrà più entrare.`, confirmLabel: 'Elimina' });
    if (!confirmed) return;
    await run(async () => {
      await deleteGuest(guest.id);
      notify('success', 'Ospite eliminato.');
    });
  };

  const field = (key: string, label: string, props: React.InputHTMLAttributes<HTMLInputElement>) => (
    <div className="min-w-0 flex-1 basis-40 stack-y-1">
      <label htmlFor={`${id}-${key}`} className="text-xs font-medium text-fg-muted">
        {label}
      </label>
      <input id={`${id}-${key}`} autoComplete="off" className={touchFieldClass} {...props} />
    </div>
  );

  return (
    <section aria-label="Ospiti" className="stack-y-2">
      <ConfirmDialog {...dialog} />
      <h3 className="text-xs font-semibold text-fg">Ospiti</h3>
      <p className="text-xs text-fg-muted leading-snug">
        Un ospite prova l'assistente con la sola ricerca web: non vede le tue conversazioni, la memoria né i servizi collegati.
      </p>
      {guests?.length === 0 && <p className="text-xs text-fg-muted">Non c'è ancora nessun ospite.</p>}
      <ul className="stack-y-2">
        {guests?.map((guest) => (
          <li key={guest.id} data-testid={`guest-${guest.id}`} className="rounded-xl border border-border bg-panel/60 p-3 stack-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="min-w-0 text-xs">
                <p className="font-semibold text-fg [overflow-wrap:anywhere]">{guest.name}</p>
                <p className="text-fg-muted">
                  {until(guest)} · {guest.last_access_at ? `entrato ${relativeTime(guest.last_access_at)}` : 'mai entrato'} · messaggi di
                  oggi: {guest.turns_today}
                </p>
              </div>
              <div className="flex flex-wrap gap-2">
                <button
                  type="button"
                  onClick={() => setChanging(changing?.id === guest.id ? null : { id: guest.id, password: '' })}
                  disabled={busy}
                  aria-expanded={changing?.id === guest.id}
                  aria-label={`Cambia password di ${guest.name}`}
                  className={touchButtonClass}
                >
                  <KeyRound size={14} aria-hidden="true" /> Cambia password
                </button>
                <button type="button" onClick={() => remove(guest)} disabled={busy} aria-label={`Elimina ${guest.name}`} className={touchButtonClass}>
                  <Trash2 size={14} aria-hidden="true" /> Elimina
                </button>
              </div>
            </div>
            {changing?.id === guest.id && (
              <form onSubmit={change} className="flex flex-wrap items-end gap-2">
                {field('change', `Password nuova per ${guest.name}`, {
                  type: 'password',
                  autoComplete: 'new-password',
                  maxLength: PASSWORD_MAX,
                  value: changing.password,
                  onChange: (e) => setChanging({ id: guest.id, password: e.target.value }),
                  autoFocus: true,
                })}
                <button type="submit" disabled={busy || !changing.password} className={touchPrimaryClass}>
                  Salva
                </button>
              </form>
            )}
          </li>
        ))}
      </ul>
      <form onSubmit={add} aria-label="Aggiungi un ospite" className="rounded-xl border border-border bg-panel/60 p-3 flex flex-wrap items-end gap-2">
        {field('name', "Nome dell'ospite", { type: 'text', maxLength: NAME_MAX, value: name, onChange: (e) => setName(e.target.value) })}
        {field('password', `Password (almeno ${PASSWORD_MIN} caratteri)`, {
          type: 'password',
          autoComplete: 'new-password',
          maxLength: PASSWORD_MAX,
          value: password,
          onChange: (e) => setPassword(e.target.value),
        })}
        <div className="min-w-0 flex-1 basis-32 stack-y-1">
          <label htmlFor={`${id}-days`} className="text-xs font-medium text-fg-muted">
            Durata
          </label>
          <select id={`${id}-days`} value={days} onChange={(e) => setDays(e.target.value)} className={touchFieldClass}>
            {DURATIONS.map((d) => (
              <option key={d.value} value={d.value}>
                {d.label}
              </option>
            ))}
          </select>
        </div>
        <button type="submit" disabled={busy || !name.trim() || !password} className={touchPrimaryClass}>
          <UserPlus size={14} aria-hidden="true" /> Aggiungi un ospite
        </button>
      </form>
    </section>
  );
};
