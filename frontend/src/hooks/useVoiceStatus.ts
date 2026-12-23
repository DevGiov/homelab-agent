import { useEffect, useState } from 'react';
import { getVoiceStatus, type VoiceStatus } from '../api/voice';
import { onModelCatalogChanged } from './useModelCatalog';

/** Se il server ascolta e legge; null finché non si sa. Si rilegge quando si chiudono le impostazioni. */
export function useVoiceStatus(): VoiceStatus | null {
  const [status, setStatus] = useState<VoiceStatus | null>(null);
  useEffect(() => {
    let alive = true;
    const read = () => {
      getVoiceStatus()
        .then((s) => alive && setStatus(s))
        .catch(() => {});
    };
    read();
    const off = onModelCatalogChanged(read);
    return () => {
      alive = false;
      off();
    };
  }, []);
  return status;
}
