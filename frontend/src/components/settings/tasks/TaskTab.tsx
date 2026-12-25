import React, { useCallback, useEffect, useState } from 'react';
import { Loader2, RefreshCw } from 'lucide-react';
import { getSection, patchSection, resetSection, type ExecutorSettings, type TaskSettings } from '../../../api/settings';
import { useConfirm } from '../../../hooks/useConfirm';
import { useFeedback } from '../../../hooks/useFeedback';
import { refreshExecutors } from '../../../hooks/useExecutors';
import { formatApiError } from '../../../utils/error';
import { settingsErrorMessage } from '../../../utils/settingsErrors';
import { ConfirmDialog } from '../../ConfirmDialog';
import { ExecutorsCard } from './ExecutorsCard';
import { TasksCard } from './TasksCard';

export type SectionId = 'tasks' | 'executors';
/**
 * Salva una modifica di una sezione; `false` se la chiamata è fallita. L'errore è già mostrato in cima alla scheda, oppure
 * va a `onError` di chi lo vuole accanto al proprio controllo.
 */
export type ApplySection = (section: SectionId, patch: object, success?: string, onError?: (message: string) => void) => Promise<boolean>;
/** Toglie ogni valore della UI di una sezione, dopo la conferma. */
export type ResetSection = (section: SectionId) => Promise<boolean>;

const SECTION_NAMES: Record<SectionId, string> = { tasks: 'i task', executors: 'gli agenti esterni' };

/** Scheda "Task": le impostazioni dei task e degli agenti esterni (T5a). Le modifiche valgono subito. */
export const TaskTab: React.FC = () => {
  const [tasks, setTasks] = useState<TaskSettings | null>(null);
  const [executors, setExecutors] = useState<ExecutorSettings | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const { feedback, notify } = useFeedback();
  const { confirm, dialog } = useConfirm();

  const store = (section: SectionId, value: unknown) => (section === 'tasks' ? setTasks(value as TaskSettings) : setExecutors(value as ExecutorSettings));

  const load = useCallback(async () => {
    const [t, e] = await Promise.allSettled([getSection<TaskSettings>('tasks'), getSection<ExecutorSettings>('executors')]);
    if (t.status === 'fulfilled') setTasks(t.value);
    if (e.status === 'fulfilled') setExecutors(e.value);
    const failed = [t, e].find((r) => r.status === 'rejected') as PromiseRejectedResult | undefined;
    if (failed) notify('error', `Impostazioni dei task non caricate: ${formatApiError(failed.reason)}`);
    setLoading(false);
  }, [notify]);

  useEffect(() => {
    load();
  }, [load]);

  const apply: ApplySection = async (section, patch, success, onError) => {
    setBusy(true);
    try {
      store(section, await patchSection(section, patch));
      if (section === 'executors') refreshExecutors();
      if (success) notify('success', success);
      return true;
    } catch (err) {
      if (onError) onError(settingsErrorMessage(err));
      else notify('error', settingsErrorMessage(err));
      return false;
    } finally {
      setBusy(false);
    }
  };

  const reset: ResetSection = async (section) => {
    const confirmed = await confirm({
      message: `Ripristinare ${SECTION_NAMES[section]} al .env? Le modifiche fatte dalla UI${section === 'executors' ? ' (token compreso)' : ''} vengono tolte.`,
      confirmLabel: 'Ripristina',
    });
    if (!confirmed) return false;
    setBusy(true);
    try {
      store(section, await resetSection(section));
      if (section === 'executors') refreshExecutors();
      notify('success', `Impostazioni ripristinate al .env.`);
      return true;
    } catch (err) {
      notify('error', settingsErrorMessage(err));
      return false;
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="stack-y-3">
      <ConfirmDialog {...dialog} />
      <div className="flex items-start justify-between gap-3">
        <p className="text-xs text-fg-muted leading-relaxed min-w-0">
          Task e agenti esterni. I valori vengono dal <code>.env</code> finché non li cambi qui. Il token si scrive e non si rilegge. Le modifiche valgono subito.
        </p>
        <button
          type="button"
          onClick={() => {
            setLoading(true);
            load();
          }}
          disabled={loading}
          aria-label="Ricarica le impostazioni dei task"
          className="p-1.5 rounded-lg border border-border text-fg-muted hover:text-fg hover:bg-panel-hover shrink-0 cursor-pointer"
          title="Ricarica"
        >
          <RefreshCw size={13} className={loading ? 'animate-spin' : ''} aria-hidden="true" />
        </button>
      </div>

      {feedback && (
        <div
          role={feedback.type === 'error' ? 'alert' : 'status'}
          className={`p-2 rounded-lg text-xs border break-words ${
            feedback.type === 'success' ? 'bg-emerald-950/40 border-emerald-800/60 text-emerald-300' : 'bg-rose-950/40 border-rose-800/60 text-rose-300'
          }`}
        >
          {feedback.text}
        </div>
      )}

      {loading && !tasks && !executors && (
        <p className="flex items-center gap-2 text-xs text-fg-muted">
          <Loader2 size={13} className="animate-spin" aria-hidden="true" /> Caricamento...
        </p>
      )}

      {tasks && <TasksCard settings={tasks} apply={apply} reset={reset} disabled={busy} />}
      {executors && <ExecutorsCard settings={executors} apply={apply} reset={reset} disabled={busy} />}
    </div>
  );
};
