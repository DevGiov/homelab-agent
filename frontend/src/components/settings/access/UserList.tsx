import React, { useId, useState } from 'react';
import { KeyRound, Trash2, Unlink, UserPlus } from 'lucide-react';
import { createUser, deleteUser, NAME_MAX, PASSWORD_MAX, PASSWORD_MIN, setUserPassword, setUserRole, unlinkUserTelegram, type Account } from '../../../api/auth';
import { errorCode } from '../../../api/http';
import { ADMIN_ROLE, GUEST_ROLE, type RoleInfo } from '../../../api/roles';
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

function until(user: Account): string {
  if (!user.expires_at) return 'Senza scadenza';
  if (user.expired) return 'Scaduto';
  return `Scade il ${new Date(user.expires_at).toLocaleString('it-IT', { dateStyle: 'short', timeStyle: 'short' })}`;
}

const tooShort = `La password deve avere almeno ${PASSWORD_MIN} caratteri.`;

interface UserListProps {
  users: Account[] | null;
  roles: RoleInfo[];
  notify: Notify;
  reload: () => Promise<void>;
}

/** Gli utenti oltre all'amministratore: chi può entrare, e con che ruolo. */
export const UserList: React.FC<UserListProps> = ({ users, roles, notify, reload }) => {
  const id = useId();
  const [name, setName] = useState('');
  const [password, setPassword] = useState('');
  const [days, setDays] = useState(DURATIONS[0].value);
  const [role, setRole] = useState(GUEST_ROLE);
  // I ruoli scelti nell'elenco e non ancora salvati, per id dell'utente
  const [picked, setPicked] = useState<Record<string, string>>({});
  // Di chi si sta cambiando la password, e quella nuova
  const [changing, setChanging] = useState<{ id: string; password: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const { confirm, dialog } = useConfirm();

  const shown = users?.filter((user) => user.role !== ADMIN_ROLE);
  // Un secondo amministratore non si crea; finché i ruoli non ci sono, c'è sempre l'ospite
  const assignable = roles.filter((r) => r.id !== ADMIN_ROLE);
  const options = assignable.length > 0 ? assignable.map((r) => ({ id: r.id, label: r.label })) : [{ id: GUEST_ROLE, label: 'Ospite' }];
  const chosen = options.some((o) => o.id === role) ? role : GUEST_ROLE;

  const run = async (action: () => Promise<void>) => {
    setBusy(true);
    try {
      await action();
    } catch (err) {
      const code = errorCode(err);
      if (code === 'bad_role') notify('error', "Quel ruolo non si può dare: forse non c'è più.");
      else notify('error', code === 'not_found' ? "Quell'utente non c'è più." : formatApiError(err));
    } finally {
      await reload();
      setBusy(false);
    }
  };

  const add = (e: React.FormEvent) => {
    e.preventDefault();
    if (busy || !name.trim()) return;
    if (password.length < PASSWORD_MIN) return notify('error', tooShort);
    run(async () => {
      await createUser(name.trim(), password, days ? Number(days) : null, chosen);
      setName('');
      setPassword('');
      notify('success', 'Utente aggiunto.');
    });
  };

  const change = (e: React.FormEvent) => {
    e.preventDefault();
    if (busy || !changing) return;
    if (changing.password.length < PASSWORD_MIN) return notify('error', tooShort);
    run(async () => {
      await setUserPassword(changing.id, changing.password);
      setChanging(null);
      notify('success', 'Password cambiata: le sue sessioni sono chiuse.');
    });
  };

  const forget = (userId: string) => setPicked((all) => Object.fromEntries(Object.entries(all).filter(([key]) => key !== userId)));

  const assign = (user: Account, next: string) =>
    run(async () => {
      await setUserRole(user.id, next);
      forget(user.id);
      notify('success', 'Ruolo cambiato.');
    });

  const remove = async (user: Account) => {
    const confirmed = await confirm({
      message: `Eliminare «${user.name}»? Non potrà più entrare, e anche le sue conversazioni e le sue richieste vengono eliminate.`,
      confirmLabel: 'Elimina',
    });
    if (!confirmed) return;
    await run(async () => {
      await deleteUser(user.id);
      notify('success', 'Utente eliminato.');
    });
  };

  const unlink = async (user: Account) => {
    const confirmed = await confirm({
      message: `Scollegare il Telegram di «${user.name}»? Non potrà più parlare con l'assistente da lì.`,
      confirmLabel: 'Scollega',
    });
    if (!confirmed) return;
    await run(async () => {
      await unlinkUserTelegram(user.id);
      notify('success', 'Telegram scollegato.');
    });
  };

  // `justify-end`: un'etichetta che va a capo non sposta il suo campo rispetto a quello accanto
  const field = (key: string, label: string, props: React.InputHTMLAttributes<HTMLInputElement>) => (
    <div className="min-w-0 flex-1 basis-40 flex flex-col justify-end gap-1">
      <label htmlFor={`${id}-${key}`} className="text-xs font-medium text-fg-muted">
        {label}
      </label>
      <input id={`${id}-${key}`} autoComplete="off" className={touchFieldClass} {...props} />
    </div>
  );

  const select = (key: string, label: string, value: string, onChange: (value: string) => void, items: React.ReactNode) => (
    <div className="min-w-0 flex-1 basis-32 flex flex-col justify-end gap-1">
      <label htmlFor={`${id}-${key}`} className="text-xs font-medium text-fg-muted">
        {label}
      </label>
      <select id={`${id}-${key}`} value={value} onChange={(e) => onChange(e.target.value)} className={touchFieldClass}>
        {items}
      </select>
    </div>
  );

  const roleItems = (current?: Account) => (
    <>
      {options.map((o) => (
        <option key={o.id} value={o.id}>
          {o.label}
        </option>
      ))}
      {current && !options.some((o) => o.id === current.role) && <option value={current.role}>{current.role_label}</option>}
    </>
  );

  return (
    <section aria-label="Utenti" className="stack-y-2">
      <ConfirmDialog {...dialog} />
      <h3 className="text-xs font-semibold text-fg">Utenti</h3>
      <p className="text-xs text-fg-muted leading-snug">
        Gli altri utenti fanno solo ciò che il loro ruolo permette: non vedono le tue conversazioni né la memoria.
      </p>
      {shown?.length === 0 && <p className="text-xs text-fg-muted">Non c'è ancora nessun altro utente.</p>}
      <ul className="stack-y-2">
        {shown?.map((user) => {
          const next = picked[user.id] ?? user.role;
          return (
            <li key={user.id} data-testid={`user-${user.id}`} className="rounded-xl border border-border bg-panel/60 p-3 stack-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="min-w-0 text-xs">
                  <p className="font-semibold text-fg [overflow-wrap:anywhere]">{user.name}</p>
                  <p className="text-fg-muted [overflow-wrap:anywhere]">
                    {user.role_label} · {until(user)} · {user.last_access_at ? `entrato ${relativeTime(user.last_access_at)}` : 'mai entrato'}{' '}
                    · messaggi di oggi: {user.turns_today}
                  </p>
                </div>
                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    onClick={() => setChanging(changing?.id === user.id ? null : { id: user.id, password: '' })}
                    disabled={busy}
                    aria-expanded={changing?.id === user.id}
                    aria-label={`Cambia password di ${user.name}`}
                    className={touchButtonClass}
                  >
                    <KeyRound size={14} aria-hidden="true" /> Cambia password
                  </button>
                  <button type="button" onClick={() => remove(user)} disabled={busy} aria-label={`Elimina ${user.name}`} className={touchButtonClass}>
                    <Trash2 size={14} aria-hidden="true" /> Elimina
                  </button>
                </div>
              </div>
              {user.telegram && (
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-xs text-fg-muted">Telegram collegato</span>
                  <button type="button" onClick={() => unlink(user)} disabled={busy} aria-label={`Scollega il Telegram di ${user.name}`} className={touchButtonClass}>
                    <Unlink size={14} aria-hidden="true" /> Scollega
                  </button>
                </div>
              )}
              {/* Il ruolo si salva con un pulsante: con la tastiera le frecce scorrono le voci senza applicarle */}
              <div className="flex flex-wrap items-end gap-2">
                {select(`role-${user.id}`, `Ruolo di ${user.name}`, next, (value) => setPicked((all) => ({ ...all, [user.id]: value })), roleItems(user))}
                {next !== user.role && (
                  <button type="button" onClick={() => assign(user, next)} disabled={busy} className={touchPrimaryClass}>
                    Cambia ruolo
                  </button>
                )}
              </div>
              {changing?.id === user.id && (
                <form onSubmit={change} className="flex flex-wrap items-end gap-2">
                  {field('change', `Password nuova per ${user.name}`, {
                    type: 'password',
                    autoComplete: 'new-password',
                    maxLength: PASSWORD_MAX,
                    value: changing.password,
                    onChange: (e) => setChanging({ id: user.id, password: e.target.value }),
                    autoFocus: true,
                  })}
                  <button type="submit" disabled={busy || !changing.password} className={touchPrimaryClass}>
                    Salva
                  </button>
                </form>
              )}
            </li>
          );
        })}
      </ul>
      <form onSubmit={add} aria-label="Aggiungi un utente" className="rounded-xl border border-border bg-panel/60 p-3 grid grid-cols-1 sm:grid-cols-2 items-end gap-2">
        {field('name', "Nome dell'utente", { type: 'text', maxLength: NAME_MAX, value: name, onChange: (e) => setName(e.target.value) })}
        {field('password', `Password (almeno ${PASSWORD_MIN} caratteri)`, {
          type: 'password',
          autoComplete: 'new-password',
          maxLength: PASSWORD_MAX,
          value: password,
          onChange: (e) => setPassword(e.target.value),
        })}
        {select('new-role', 'Ruolo', chosen, setRole, roleItems())}
        {select(
          'days',
          'Durata',
          days,
          setDays,
          DURATIONS.map((d) => (
            <option key={d.value} value={d.value}>
              {d.label}
            </option>
          )),
        )}
        <button type="submit" disabled={busy || !name.trim() || !password} className={`${touchPrimaryClass} sm:col-span-2 sm:justify-self-start`}>
          <UserPlus size={14} aria-hidden="true" /> Aggiungi un utente
        </button>
      </form>
    </section>
  );
};
