import { useEffect, useState } from 'react';
import { getGpuStatus, type GpuStatus } from '../api/providers';

export const GPU_POLL_MS = 20_000;

/** Se un gioco occupa la GPU dei modelli locali. Si rilegge mentre la pagina si vede; un errore lascia lo stato di prima. */
export function useGpuStatus(): GpuStatus {
  const [status, setStatus] = useState<GpuStatus>({ busy: false });

  useEffect(() => {
    let active = true;
    const refresh = () => {
      if (document.visibilityState === 'hidden') return;
      getGpuStatus().then(
        (next) => active && setStatus((prev) => (JSON.stringify(prev) === JSON.stringify(next) ? prev : next)),
        () => {},
      );
    };
    refresh();
    const timer = setInterval(refresh, GPU_POLL_MS);
    document.addEventListener('visibilitychange', refresh);
    return () => {
      active = false;
      clearInterval(timer);
      document.removeEventListener('visibilitychange', refresh);
    };
  }, []);

  return status;
}
