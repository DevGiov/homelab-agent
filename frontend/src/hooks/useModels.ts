import { useEffect, useState } from 'react';
import { externalErrorMessage, getExecutorModels, type ExecutorModels } from '../api/executors';

export interface ModelsState {
  data: ExecutorModels | null;
  loading: boolean;
}

/** I modelli per le CLI con il modello in casa. Si leggono solo quando serve (`enabled`), e di nuovo ogni volta che torna a
 * servire: quello caricato cambia. */
export function useModels(enabled: boolean): ModelsState {
  const [data, setData] = useState<ExecutorModels | null>(null);

  useEffect(() => {
    if (!enabled) return;
    let alive = true;
    getExecutorModels()
      .then((found) => alive && setData(found))
      .catch((err) => alive && setData({ models: [], default: null, in_use: null, reason: externalErrorMessage(err) }));
    return () => {
      alive = false;
      setData(null);
    };
  }, [enabled]);

  return { data, loading: enabled && !data };
}
