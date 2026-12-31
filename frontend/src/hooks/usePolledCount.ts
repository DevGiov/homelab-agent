import { useEffect, useState } from 'react';

export const COUNT_REFRESH_MS = 60_000;

/**
 * Un numero per la navigazione. Si rilegge ogni minuto finché la pagina si vede, quando torna visibile e quando
 * `subscribe` avverte che è cambiato da qui; nascosta non chiede niente. Un errore non si mostra: resta il numero di prima.
 * `read` e `subscribe` devono essere stabili.
 */
export function usePolledCount(read: () => Promise<number>, subscribe: (listener: () => void) => () => void): number {
  const [count, setCount] = useState(0);

  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setInterval> | undefined;
    const visible = () => document.visibilityState !== 'hidden';

    const refresh = () => {
      if (!visible()) return;
      read().then(
        (value) => active && setCount(value),
        () => {},
      );
    };
    const watch = () => {
      clearInterval(timer);
      if (!visible()) return;
      refresh();
      timer = setInterval(refresh, COUNT_REFRESH_MS);
    };

    watch();
    document.addEventListener('visibilitychange', watch);
    const unsubscribe = subscribe(refresh);
    return () => {
      active = false;
      clearInterval(timer);
      document.removeEventListener('visibilitychange', watch);
      unsubscribe();
    };
  }, [read, subscribe]);

  return count;
}
