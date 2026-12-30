import React, { useEffect, useState } from 'react';
import { Loader2 } from 'lucide-react';
import { sessionNumber, setRole } from '../../api/access';
import { getMe, roleOf } from '../../api/auth';
import { errorCode } from '../../api/http';
import { useAccess } from '../../hooks/useAccess';
import { LazyBoundary } from '../LazyBoundary';
import { LoginPage } from './LoginPage';

const GuestPage = React.lazy(() => import('./GuestPage').then((m) => ({ default: m.GuestPage })));

/**
 * La pagina di login quando serve. Se l'app era in uso resta montata sotto (bozze, finestre aperte e turno in corso si
 * ritrovano); se non lo era, o dopo «Esci», si monta da capo appena entrati, sulla stessa URL.
 *
 * Con un utente, l'app si monta solo dopo aver saputo chi è entrato: per chi non è l'amministratore c'è la pagina
 * dell'utente e l'app non si carica nemmeno, così non chiama le route che gli sono chiuse.
 */
export const AuthGate: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const { login, locked, covering, role, configured } = useAccess();
  const asking = configured && login && !locked && role === null;
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    if (!asking) return;
    let active = true;
    setFailed(false);
    getMe().then(
      (me) => active && setRole(roleOf(me)),
      // Senza sessione ci pensa il client HTTP, che porta al login
      (err) => active && errorCode(err) !== 'login_required' && setFailed(true),
    );
    return () => {
      active = false;
    };
  }, [asking, attempt]);

  // Senza un utente c'è solo l'amministratore
  const who = login ? role : 'admin';
  const shown = configured && (!locked || covering);
  return (
    <>
      {shown && who === 'admin' && children}
      {shown && who === 'guest' && (
        <LazyBoundary title="Errore nella pagina">
          {/* Una sessione nuova non ha la conversazione di prima */}
          <GuestPage key={sessionNumber()} />
        </LazyBoundary>
      )}
      {shown && who === null && (
        <main className="min-h-dvh flex items-center justify-center p-4 bg-bg text-fg">
          {failed ? (
            <div role="alert" className="text-xs text-center stack-y-3">
              <p>Il server non risponde.</p>
              <button
                type="button"
                onClick={() => setAttempt((n) => n + 1)}
                className="min-h-11 px-4 rounded-xl border border-border hover:bg-panel-hover cursor-pointer"
              >
                Riprova
              </button>
            </div>
          ) : (
            <Loader2 size={20} className="animate-spin text-fg-muted" role="status" aria-label="Caricamento" />
          )}
        </main>
      )}
      {locked && <LoginPage sessionEnded={covering} />}
    </>
  );
};
