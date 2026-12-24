import { useEffect, useState } from 'react';
import { listNotes } from '../api/notes';
import { subscribeNotesChanged } from './noteEvents';

/** Quanti appunti aperti ci sono, per il numero sulla scheda. `null` finché non si sa (o se non si riesce a leggerlo). */
export function useOpenNotes(): number | null {
  const [count, setCount] = useState<number | null>(null);

  useEffect(() => {
    let active = true;
    let latest = 0;
    const read = () => {
      const mine = ++latest;
      listNotes({ status: 'open', limit: 1 }).then(
        (page) => active && mine === latest && setCount(page.total),
        () => {},
      );
    };
    read();
    const unsubscribe = subscribeNotesChanged(read);
    return () => {
      active = false;
      unsubscribe();
    };
  }, []);

  return count;
}
