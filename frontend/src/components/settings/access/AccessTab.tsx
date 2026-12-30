import React, { useCallback, useEffect, useState } from 'react';
import { Loader2, LogOut } from 'lucide-react';
import { setLogin } from '../../../api/access';
import { getMe, logout, type Me } from '../../../api/auth';
import { useFeedback } from '../../../hooks/useFeedback';
import { formatApiError } from '../../../utils/error';
import { FeedbackLine } from '../FeedbackLine';
import { touchButtonClass } from '../touchStyles';
import { KeyList } from './KeyList';
import { PasswordForm } from './PasswordForm';
import { SessionList } from './SessionList';
import { SetupForm } from './SetupForm';
import { UsersSection } from './UsersSection';

/** «Accesso»: il primo utente, oppure la sua password, le sessioni aperte, le chiavi per gli script, gli utenti e i ruoli. */
export const AccessTab: React.FC = () => {
  const [me, setMe] = useState<Me | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [leaving, setLeaving] = useState(false);
  // Cambia dopo una password nuova: le altre sessioni si sono chiuse, forse anche le chiavi
  const [revision, setRevision] = useState(0);
  const [keyCount, setKeyCount] = useState(0);
  const { feedback, notify } = useFeedback();

  const load = useCallback(async () => {
    try {
      const next = await getMe();
      if (next.login) setLogin(true);
      setMe(next);
      setLoadError(null);
    } catch (err) {
      setLoadError(formatApiError(err));
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const exit = async () => {
    setLeaving(true);
    try {
      await logout();
    } catch (err) {
      notify('error', formatApiError(err));
      setLeaving(false);
    }
  };

  if (loadError) {
    return (
      <div role="alert" className="rounded-lg border border-rose-800/60 bg-rose-950/40 p-2.5 text-xs text-rose-300 stack-y-2">
        <p className="[overflow-wrap:anywhere]">Accesso non caricato: {loadError}</p>
        <button type="button" onClick={load} className={touchButtonClass}>
          Riprova
        </button>
      </div>
    );
  }
  if (!me) {
    return (
      <p className="flex items-center gap-2 text-xs text-fg-muted">
        <Loader2 size={13} className="animate-spin" aria-hidden="true" /> Caricamento...
      </p>
    );
  }
  if (!me.login || !me.user) return <SetupForm onDone={load} />;

  return (
    <div className="stack-y-4">
      <FeedbackLine feedback={feedback} />
      <div className="flex items-center justify-between gap-3">
        <p className="min-w-0 text-xs text-fg-muted [overflow-wrap:anywhere]">
          Sei entrato come <strong className="text-fg">{me.user.name}</strong>
        </p>
        <button type="button" onClick={exit} disabled={leaving} className={`${touchButtonClass} shrink-0`}>
          <LogOut size={14} aria-hidden="true" /> Esci
        </button>
      </div>
      <PasswordForm
        userName={me.user.name}
        hasKeys={keyCount > 0}
        onChanged={(keysRevoked) => {
          setRevision((n) => n + 1);
          notify('success', `Password cambiata: le altre sessioni sono chiuse${keysRevoked ? ' e le chiavi degli script revocate' : ''}.`);
        }}
      />
      <SessionList revision={revision} notify={notify} />
      <KeyList revision={revision} notify={notify} onCount={setKeyCount} />
      <UsersSection notify={notify} />
    </div>
  );
};
