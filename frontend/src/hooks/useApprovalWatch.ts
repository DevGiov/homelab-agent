// Una richiesta in attesa può essere decisa altrove (la pagina Automazioni, un'altra scheda, un canale): finché la scheda è a
// schermo si chiede al server se l'aspetta ancora.
import { useEffect, useRef } from 'react';
import { listApprovals } from '../api/approvals';

export const APPROVAL_WATCH_MS = 10_000;

/** `onGone` quando il server non elenca più la richiesta: la prima volta, e basta. */
export function useApprovalWatch(requestId: string, active: boolean, onGone: () => void): void {
  const gone = useRef(onGone);
  gone.current = onGone;

  useEffect(() => {
    if (!active) return;
    let alive = true;
    const ask = async () => {
      if (document.visibilityState === 'hidden') return;
      try {
        const pending = await listApprovals();
        if (alive && !pending.some((a) => a.request_id === requestId)) gone.current();
      } catch {
        // Senza risposta la scheda resta: a dire se vale ancora è il server, al momento del «Sì»
      }
    };
    void ask();
    const timer = setInterval(ask, APPROVAL_WATCH_MS);
    document.addEventListener('visibilitychange', ask);
    return () => {
      alive = false;
      clearInterval(timer);
      document.removeEventListener('visibilitychange', ask);
    };
  }, [requestId, active]);
}
