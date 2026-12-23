import { useEffect, useState } from 'react';
import { getVoiceStatus, type VoiceStatus } from '../api/voice';

/** Se il server ha un modello per la voce; null finché non si sa, o se non ce l'ha: i pulsanti non compaiono. */
export function useVoiceStatus(): VoiceStatus | null {
  const [status, setStatus] = useState<VoiceStatus | null>(null);
  useEffect(() => {
    let alive = true;
    getVoiceStatus()
      .then((s) => alive && setStatus(s?.enabled ? s : null))
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, []);
  return status;
}
