import React from 'react';
import { ArrowDownToLine, MessagesSquare, RotateCcw, SkipForward } from 'lucide-react';
import { itemStatusLabel, type ItemStatus, type ProjectItem } from '../../api/projects';
import { useCliName } from '../../hooks/useExecutors';
import { secondaryButtonClass } from '../settings/channels/channelStyles';

const EMPTY_PLAN_TEXT = 'Nessun lavoro nel piano: chiedi all\'agente, nella conversazione del progetto, di scriverlo con project_set_plan.';

const STATUS_STYLE: Record<ItemStatus, string> = {
  planned: 'border-border text-fg-muted',
  running: 'border-accent/40 bg-accent/10 text-accent-text',
  done: 'border-emerald-500/40 bg-emerald-500/10 text-emerald-300',
  failed: 'border-rose-500/40 bg-rose-500/10 text-rose-300',
  canceled: 'border-amber-500/40 bg-amber-500/10 text-amber-300',
  skipped: 'border-border text-fg-muted',
};

const WAITING_LABEL = 'In attesa di conferma';

/** `waiting`: il lavoro è `running`, ma il suo task aspetta un'approvazione nella conversazione del progetto (T-6). */
const ItemStatusBadge: React.FC<{ status: ItemStatus; waiting: boolean }> = ({ status, waiting }) => (
  <span
    data-testid="item-status"
    className={`px-2 py-0.5 rounded-full text-xs font-medium border w-fit ${waiting ? STATUS_STYLE.canceled : (STATUS_STYLE[status] ?? STATUS_STYLE.planned)}`}
  >
    {waiting ? WAITING_LABEL : itemStatusLabel(status)}
  </span>
);

/** Chi esegue il lavoro: l'agente locale (con la modalità) o una CLI esterna con il suo repository. */
function executorLabel(item: ProjectItem, cliName: (cli: string) => string): string {
  if (item.executor === 'local') return item.mode === 'ask' ? 'Agente locale · ask' : 'Agente locale';
  return `${cliName(item.executor)}${item.repo ? ` · ${item.repo}` : ''}`;
}

interface Props {
  items: ProjectItem[];
  /** Con la fase "In esecuzione" o "Verifica" si può riprovare e saltare. */
  actionable: boolean;
  busy: boolean;
  /** I task del progetto: il link "Vai al task" compare solo per quelli presenti nell'elenco. */
  taskIds: ReadonlySet<string>;
  /** I task del progetto fermi su un'approvazione: il loro lavoro appare "in attesa di conferma". */
  waitingTaskIds?: ReadonlySet<string>;
  onRetry: (item: ProjectItem) => void;
  onSkip: (item: ProjectItem) => void;
  onShowTask: (taskId: string) => void;
  /** Apre la conversazione del progetto, dove sta la scheda di approvazione. */
  onOpenThread?: () => void;
}

/** Il piano del progetto: i lavori nell'ordine, ognuno con esecutore, dipendenze, stato e le azioni dello stato. */
export const ProjectPlan: React.FC<Props> = ({ items, actionable, busy, taskIds, waitingTaskIds, onRetry, onSkip, onShowTask, onOpenThread }) => {
  const cliName = useCliName();
  return (
    <section aria-label="Piano dei lavori" className="stack-y-2">
      <h3 className="text-xs font-semibold text-fg-muted uppercase tracking-wide">Piano dei lavori</h3>
      {items.length === 0 ? (
        <p className="text-xs text-fg-muted">{EMPTY_PLAN_TEXT}</p>
      ) : (
        <ol className="stack-y-2">
          {items.map((item, i) => {
            const canRetry = actionable && (item.status === 'failed' || item.status === 'canceled');
            const waiting = item.status === 'running' && !!item.task_id && !!waitingTaskIds?.has(item.task_id);
            const canSkip = actionable && (item.status === 'planned' || item.status === 'failed' || item.status === 'canceled');
            return (
              <li key={item.id} data-testid={`plan-item-${item.key}`} className="rounded-xl border border-border bg-panel/60 p-3 stack-y-2 min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-xs text-fg-muted">{i + 1}.</span>
                  <ItemStatusBadge status={item.status} waiting={waiting} />
                  <span data-testid="item-executor" className="px-1.5 py-0.5 rounded-sm text-xs font-medium border border-border text-fg-muted [overflow-wrap:anywhere]">
                    {executorLabel(item, cliName)}
                  </span>
                </div>
                <p className="text-sm font-semibold text-fg [overflow-wrap:anywhere]">{item.title}</p>
                {item.depends_on.length > 0 && (
                  <p className="text-xs text-fg-muted [overflow-wrap:anywhere]">
                    Dopo: <span className="font-mono text-fg">{item.depends_on.join(', ')}</span>
                  </p>
                )}
                {item.status === 'failed' && item.reason && (
                  <p role="note" className="text-xs text-rose-300 [overflow-wrap:anywhere]">
                    Motivo: {item.reason}
                  </p>
                )}
                {waiting && (
                  <p role="note" className="text-xs text-amber-300 [overflow-wrap:anywhere]">
                    Aspetta la tua conferma: la scheda è nella conversazione del progetto. I lavori che ne dipendono restano fermi.
                  </p>
                )}
                {(canRetry || canSkip || waiting || (item.task_id && taskIds.has(item.task_id))) && (
                  <div className="flex flex-wrap items-center gap-2">
                    {item.task_id && taskIds.has(item.task_id) && (
                      <button type="button" onClick={() => onShowTask(item.task_id!)} className={secondaryButtonClass}>
                        <ArrowDownToLine size={12} aria-hidden="true" /> Vai al task
                      </button>
                    )}
                    {waiting && onOpenThread && (
                      <button type="button" onClick={onOpenThread} disabled={busy} className={secondaryButtonClass}>
                        <MessagesSquare size={12} aria-hidden="true" /> Apri la conversazione del progetto
                      </button>
                    )}
                    {canRetry && (
                      <button type="button" disabled={busy} onClick={() => onRetry(item)} className={secondaryButtonClass}>
                        <RotateCcw size={12} aria-hidden="true" /> Riprova
                      </button>
                    )}
                    {canSkip && (
                      <button type="button" disabled={busy} onClick={() => onSkip(item)} className={secondaryButtonClass}>
                        <SkipForward size={12} aria-hidden="true" /> Salta
                      </button>
                    )}
                  </div>
                )}
              </li>
            );
          })}
        </ol>
      )}
    </section>
  );
};
