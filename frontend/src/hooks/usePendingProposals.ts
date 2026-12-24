import { useEffect, useState } from 'react';
import { listProposals } from '../api/perception';
import { subscribeProposalsChanged } from './proposalEvents';

export const PENDING_REFRESH_MS = 60_000;

/**
 * Quante proposte aspettano una decisione, per il numero nella navigazione. Si rilegge ogni minuto finché la pagina si
 * vede, e quando torna visibile; nascosta non chiede niente. Un errore non si mostra: resta il numero di prima.
 */
export function usePendingProposals(): number {
  const [count, setCount] = useState(0);

  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setInterval> | undefined;
    const visible = () => document.visibilityState !== 'hidden';

    const read = () => {
      if (!visible()) return;
      listProposals({ status: 'pending', limit: 1 }).then(
        (page) => active && setCount(page.total),
        () => {},
      );
    };
    const watch = () => {
      clearInterval(timer);
      if (!visible()) return;
      read();
      timer = setInterval(read, PENDING_REFRESH_MS);
    };

    watch();
    document.addEventListener('visibilitychange', watch);
    const unsubscribe = subscribeProposalsChanged(read);
    return () => {
      active = false;
      clearInterval(timer);
      document.removeEventListener('visibilitychange', watch);
      unsubscribe();
    };
  }, []);

  return count;
}
