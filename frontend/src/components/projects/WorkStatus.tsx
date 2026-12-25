import React, { useId } from 'react';
import { Play } from 'lucide-react';
import type { ProjectDetail } from '../../api/projects';
import { formatWhen } from '../../utils/taskLabels';
import { saveButtonClass } from '../settings/channels/channelStyles';

const SERVER = 'server';
const who = (name: string) => (name === SERVER ? 'un agente sul server' : name);

interface Props {
  project: ProjectDetail;
  /** Gli agenti esterni sono pronti: senza, non si può continuare da qui. */
  ready: boolean;
  onContinue: () => void;
}

/** In cima alla pagina: chi ha il lavoro, su quale ramo, e il pulsante per farlo continuare a un agente. */
export const WorkStatus: React.FC<Props> = ({ project, ready, onContinue }) => {
  const reason = useId();
  const card = project.card ?? null;
  const holder = card?.holder || '';
  const branch = card?.branch || project.code_branch;
  const title = holder
    ? `Ha il lavoro ${who(holder)}`
    : !card && project.files === null
      ? 'Non so chi ha il lavoro: la scheda non è raggiungibile'
      : 'Il lavoro è libero';
  const noRepo = !project.code_repo;

  return (
    <section aria-label="Stato del lavoro" className="rounded-xl border border-border bg-panel/60 p-3 flex flex-col sm:flex-row sm:items-center gap-3 min-w-0">
      <div className="flex-1 min-w-0 stack-y-1">
        <p className="text-sm font-semibold text-fg [overflow-wrap:anywhere]">
          {title}
          {holder && card?.since ? <span className="font-normal text-fg-muted"> dal {formatWhen(card.since)}</span> : null}
        </p>
        {branch && (
          <p className="text-xs text-fg-muted [overflow-wrap:anywhere]">
            Ramo: <code className="font-mono text-fg">{branch}</code>
          </p>
        )}
        {card?.updated && (
          <p className="text-xs text-fg-muted [overflow-wrap:anywhere]">
            Scheda aggiornata il {formatWhen(card.updated)}
            {card.updated_by ? ` da ${who(card.updated_by)}` : ''}
          </p>
        )}
      </div>
      {ready && (
        <div className="stack-y-1 sm:text-right">
          <button type="button" onClick={onContinue} disabled={noRepo} aria-describedby={noRepo ? reason : undefined} className={`${saveButtonClass} justify-center w-full sm:w-auto`}>
            <Play size={12} aria-hidden="true" /> Continua con un agente
          </button>
          {noRepo && (
            <p id={reason} className="text-xs text-fg-muted">
              Prima collega un repository di codice.
            </p>
          )}
        </div>
      )}
    </section>
  );
};
