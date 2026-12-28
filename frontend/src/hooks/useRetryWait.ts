import { useCallback, useEffect, useState } from 'react';
import { ApiError } from '../api/http';

interface Wait {
  message: string;
  seconds: number;
  until: number;
}

/**
 * L'attesa di un 429 (`wait` o `busy`): il messaggio del backend con i secondi che mancano, finché non sono finiti. Il
 * conto si fa sull'orologio e non sui battiti, che un telefono in pausa salta.
 */
export function useRetryWait() {
  const [wait, setWait] = useState<Wait | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const left = wait ? Math.max(0, Math.ceil((wait.until - now) / 1000)) : 0;
  const running = left > 0;

  useEffect(() => {
    if (!running) return;
    const timer = setInterval(() => setNow(Date.now()), 500);
    return () => clearInterval(timer);
  }, [running]);

  /** Vero se l'errore è un'attesa, che da qui in poi si conta. */
  const take = useCallback((err: unknown): boolean => {
    if (!(err instanceof ApiError) || err.status !== 429 || !err.retryAfter) return false;
    const from = Date.now();
    setNow(from);
    setWait({ message: err.message, seconds: err.retryAfter, until: from + err.retryAfter * 1000 });
    return true;
  }, []);
  const clear = useCallback(() => setWait(null), []);

  let message: string | null = null;
  if (wait && running) {
    const number = new RegExp(`\\b${wait.seconds}\\b`);
    message = number.test(wait.message) ? wait.message.replace(number, String(left)) : `${wait.message} (${left} s)`;
  }

  return { waiting: running, message, take, clear };
}
