import { useCallback, useEffect, useRef, useState } from 'react';
import { ApiError } from '../api/http';
import { listUserRequests, type UserRequest } from '../api/userRequests';
import { useAccess } from './useAccess';

/**
 * Le richieste degli utenti all'amministratore, rilette ogni `interval` ms. Senza login non ci sono utenti e non si chiede
 * niente; dopo un 403 o un 404 non si chiede più. Un altro errore lascia l'elenco di prima.
 */
export function useUserRequests(interval: number) {
  const { login } = useAccess();
  const [requests, setRequests] = useState<UserRequest[]>([]);
  // Anche quelle chiuse, quando le si chiede
  const [all, setAll] = useState(false);
  const [refused, setRefused] = useState(false);
  // Solo la risposta dell'ultima lettura vale: una partita prima di una decisione la farebbe tornare in attesa
  const latest = useRef(0);
  const available = login && !refused;

  const reload = useCallback(async () => {
    if (!available) return;
    const read = ++latest.current;
    try {
      const next = await listUserRequests(all);
      if (read === latest.current) setRequests(next);
    } catch (err) {
      if (err instanceof ApiError && (err.status === 403 || err.status === 404)) setRefused(true);
    }
  }, [available, all]);

  useEffect(() => {
    if (!available) return;
    reload();
    const timer = setInterval(reload, interval);
    return () => clearInterval(timer);
  }, [available, reload, interval]);

  const shown = available ? requests : [];
  return { available, requests: shown, pending: shown.filter((r) => r.status === 'pending').length, all, setAll, reload };
}
