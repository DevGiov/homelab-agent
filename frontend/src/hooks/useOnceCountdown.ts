import { useEffect, useState } from 'react';
import { listApprovals } from '../api/approvals';
import { isOnce, noteTimeLeft, onceTtlSeconds, timeLeft } from '../utils/onceApproval';

interface OnceCountdownOptions {
  requestId: string;
  commandPrefix?: string | null;
  createdAt?: string | null;
  expiresAt?: string | null;
  /** Da quanti secondi esiste, secondo il server (l'elenco delle richieste in attesa). */
  ageSeconds?: number;
  /** Senza `ageSeconds`: l'età si chiede al server, anche quando la pagina torna in vista. */
  askServer?: boolean;
  /** Già decisa: niente conto. */
  done?: boolean;
}

/**
 * Il conto alla rovescia di una richiesta `once:`. `secondsLeft` è `null` per le altre. `gone`: il server non la elenca più
 * tra quelle in attesa (scaduta, o decisa altrove).
 */
export function useOnceCountdown({ requestId, commandPrefix, createdAt, expiresAt, ageSeconds, askServer, done }: OnceCountdownOptions) {
  const active = isOnce(commandPrefix) && !done;
  const ttl = onceTtlSeconds(createdAt, expiresAt);
  if (active) noteTimeLeft(requestId, ttl - (ageSeconds ?? 0));
  const [, setTick] = useState(0);
  const [gone, setGone] = useState(false);
  const secondsLeft = active ? (gone ? 0 : timeLeft(requestId)) : null;
  const running = secondsLeft !== null && secondsLeft > 0;

  useEffect(() => {
    if (!running) return;
    const timer = setInterval(() => setTick((n) => n + 1), 1000);
    return () => clearInterval(timer);
  }, [running]);

  useEffect(() => {
    if (!active || !askServer) return;
    let alive = true;
    const ask = async () => {
      if (document.visibilityState === 'hidden') return;
      try {
        const item = (await listApprovals()).find((a) => a.request_id === requestId);
        if (!alive) return;
        if (!item) {
          setGone(true);
          return;
        }
        noteTimeLeft(requestId, ttl - item.age_seconds);
        setTick((n) => n + 1);
      } catch {
        // Senza risposta resta il conto di qui; a dire se vale ancora è il server, al momento del «Sì»
      }
    };
    ask();
    document.addEventListener('visibilitychange', ask);
    return () => {
      alive = false;
      document.removeEventListener('visibilitychange', ask);
    };
  }, [active, askServer, requestId, ttl]);

  return { secondsLeft, gone };
}
