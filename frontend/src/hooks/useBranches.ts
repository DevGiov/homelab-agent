import { useCallback, useEffect, useState } from 'react';
import { externalErrorMessage, getExecutorBranches, type ExecutorBranches } from '../api/executors';
import { getSection, type ExecutorSettings } from '../api/settings';

export interface BranchesState {
  data: ExecutorBranches | null;
  error: string | null;
  loading: boolean;
  reload: () => void;
}

/** I rami di un repository (il runner fa prima un `fetch`, può volerci un po'). Senza repository non chiede niente. */
export function useBranches(repo: string | null): BranchesState {
  const [result, setResult] = useState<{ repo: string; data: ExecutorBranches | null; error: string | null } | null>(null);
  const [tick, setTick] = useState(0);

  useEffect(() => {
    if (!repo) return;
    let alive = true;
    getExecutorBranches(repo)
      .then((data) => alive && setResult({ repo, data, error: null }))
      .catch((err) => alive && setResult({ repo, data: null, error: externalErrorMessage(err) }));
    return () => {
      alive = false;
    };
  }, [repo, tick]);

  const reload = useCallback(() => {
    setResult(null);
    setTick((t) => t + 1);
  }, []);

  // Una risposta di un altro repository non vale
  const current = result && result.repo === repo ? result : null;
  return { data: current?.data ?? null, error: current?.error ?? null, loading: !!repo && !current, reload };
}

/** I repository approvati, per dire che il ramo si pubblica da solo. Senza risposta nessuno: si chiede con la casella. */
export function useApprovedRepos(): string[] {
  const [approved, setApproved] = useState<string[]>([]);
  useEffect(() => {
    let alive = true;
    getSection<ExecutorSettings>('executors')
      .then((s) => alive && setApproved(s.approved_repos?.value ?? []))
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, []);
  return approved;
}
