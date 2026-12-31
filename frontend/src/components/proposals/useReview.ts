import { useCallback, useEffect, useRef, useState } from 'react';
import { changeReview, getReview, startReview, type ReviewStatus } from '../../api/review';
import { formatApiError } from '../../utils/error';

export const REVIEW_POLL_MS = 3000;

/**
 * La revisione di sé: il suo stato (riletto da solo mentre gira, se la pagina si vede), l'avvio a mano e quella
 * settimanale. `status` resta null finché non lo si è letto, e con un server che non ha la revisione.
 * `onFinished`: un giro è finito mentre lo si guardava.
 */
export function useReview(onFinished: () => void) {
  const [status, setStatus] = useState<ReviewStatus | null>(null);
  const [starting, setStarting] = useState(false);
  /** Il valore chiesto all'interruttore, finché il server non risponde. */
  const [wanted, setWanted] = useState<boolean | null>(null);
  const [error, setError] = useState<string | null>(null);
  const latest = useRef<ReviewStatus | null>(null);
  const finished = useRef(onFinished);
  const alive = useRef(false);
  // Cresce a ogni risposta di una modifica: una lettura chiesta prima non ci scrive sopra
  const generation = useRef(0);

  useEffect(() => {
    finished.current = onFinished;
  }, [onFinished]);

  const apply = useCallback((next: ReviewStatus) => {
    const before = latest.current;
    latest.current = next;
    setStatus(next);
    // Finito tra due letture, anche senza averlo visto girare (il giro settimanale)
    if (before && !next.running && (before.running || before.last_run !== next.last_run)) finished.current();
  }, []);

  const read = useCallback(async () => {
    const mine = generation.current;
    try {
      const next = await getReview();
      if (alive.current && mine === generation.current) apply(next);
    } catch {
      // Resta ciò che si sapeva: senza una prima lettura il riquadro non compare
    }
  }, [apply]);

  /** La risposta di una modifica vale più delle letture ancora per strada. */
  const applyChange = useCallback(
    (next: ReviewStatus) => {
      if (!alive.current) return;
      generation.current++;
      apply(next);
    },
    [apply],
  );

  useEffect(() => {
    alive.current = true;
    void read();
    return () => {
      alive.current = false;
    };
  }, [read]);

  const running = status?.running === true;
  useEffect(() => {
    let timer: ReturnType<typeof setInterval> | undefined;
    const visible = () => document.visibilityState !== 'hidden';
    const watch = () => {
      clearInterval(timer);
      if (running && visible()) timer = setInterval(() => void read(), REVIEW_POLL_MS);
    };
    const changed = () => {
      watch();
      if (visible()) void read();
    };
    watch();
    document.addEventListener('visibilitychange', changed);
    return () => {
      clearInterval(timer);
      document.removeEventListener('visibilitychange', changed);
    };
  }, [running, read]);

  const start = async () => {
    if (starting || latest.current?.running) return;
    setStarting(true);
    setError(null);
    try {
      const { started, reason } = await startReview();
      // Partita, o già in corso: si segue fino alla fine, anche se è brevissima
      if (started || reason === 'running') applyChange({ ...latest.current!, running: true });
      else setError('La revisione non è partita.');
    } catch (err) {
      setError(`La revisione non è partita: ${formatApiError(err)}`);
    } finally {
      setStarting(false);
    }
  };

  const setEnabled = async (enabled: boolean) => {
    if (wanted !== null) return;
    setWanted(enabled);
    setError(null);
    try {
      applyChange(await changeReview(enabled));
    } catch (err) {
      setError(`La modifica non è riuscita: ${formatApiError(err)}`);
      // L'interruttore torna a ciò che dice il server
      void read();
    } finally {
      setWanted(null);
    }
  };

  return { status, starting, enabled: wanted ?? status?.enabled ?? false, error, start, setEnabled };
}
