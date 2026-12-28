import React, { useId, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Loader2, Play, X } from 'lucide-react';
import { EXTERNAL_ERROR_MESSAGES, EXTERNAL_REQUEST_MAX, startErrorField, startWithConfirms, type ExecutorsInfo, type StartField } from '../../api/executors';
import { errorCode } from '../../api/http';
import { CONTINUE_REQUEST, continueProject, projectErrorMessage, type ProjectDetail } from '../../api/projects';
import { useApprovedRepos, type BranchesState } from '../../hooks/useBranches';
import { useConfirm } from '../../hooks/useConfirm';
import { useModalFocus } from '../../hooks/useModalFocus';
import { useModels } from '../../hooks/useModels';
import { branchOption } from '../../utils/branchLabels';
import { readLastCli, saveLastCli } from '../../utils/externalPrefs';
import { ConfirmDialog } from '../ConfirmDialog';
import { saveButtonClass, secondaryButtonClass } from '../settings/channels/channelStyles';
import { inputClass, labelClass } from '../settings/providers/providerStyles';
import { BaseField, CliField, FieldError, ModelField, PublishField } from '../tasks/StartFields';

/** I rami che l'elenco del remoto contiene: un altro ramo della scheda non si può controllare da qui. */
const LISTED_PREFIX = /^(wip|agent)\//;

interface Props {
  project: ProjectDetail;
  info: ExecutorsInfo;
  branches: BranchesState;
  /** Il ramo scelto dall'elenco dei rami; senza, si propone quello della scheda. */
  from: string | null;
  onClose: () => void;
  onStarted: () => void;
}

/** "Continua con un agente": tutto è già compilato, basta un secondo tocco per avviare. */
export const ContinueDialog: React.FC<Props> = ({ project, info, branches, from, onClose, onStarted }) => {
  const id = useId();
  const { confirm, dialog } = useConfirm();
  const ref = useRef<HTMLDivElement>(null);
  const focusRef = useRef<HTMLButtonElement>(null);
  const clis = useMemo(() => info.clis.filter((c) => c.enabled && c.available), [info]);
  const [cli, setCli] = useState<string>(readLastCli);
  const chosenCli = clis.some((c) => c.id === cli) ? cli : clis[0]?.id ?? '';
  // Il modello si sceglie solo per una CLI che ce l'ha in casa
  const local = clis.some((c) => c.id === chosenCli && c.local);
  const models = useModels(local);
  const [model, setModel] = useState('');
  const chosenModel = local && models.data?.models.some((m) => m.name === model) ? model : '';
  const [request, setRequest] = useState(CONTINUE_REQUEST);
  const [picked, setPicked] = useState<string | null>(from);
  const [publish, setPublish] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<{ field: StartField; message: string } | null>(null);
  const approved = useApprovedRepos().includes(project.code_repo ?? '');
  useModalFocus(ref, { onClose: busy ? undefined : onClose, initialFocus: focusRef });

  // Il ramo proposto è quello della scheda, se c'è ancora; altrimenti quello collegato al progetto
  const linked = project.code_branch || branches.data?.default || '';
  const cardBranch = project.card?.branch || '';
  const listed = branches.data?.branches ?? [];
  const cardListed = listed.some((b) => b.name === cardBranch);
  const cardUsable = !!cardBranch && cardBranch !== linked && (!branches.data || cardListed || !LISTED_PREFIX.test(cardBranch));
  const proposed = cardUsable ? cardBranch : linked;
  const base = picked ?? proposed;
  // Senza una scelta, e senza aver potuto controllare il ramo della scheda, decide il backend (stessa regola)
  const baseRef = picked ?? (branches.data && (!cardUsable || cardListed) ? proposed : '');

  const options = [
    { value: linked, label: linked ? `${linked} (ramo del progetto)` : 'Ramo principale' },
    ...listed.filter((b) => b.name !== linked).map(branchOption),
  ];
  if (base && !options.some((o) => o.value === base)) options.push({ value: base, label: base });
  const errorFor = (field: StartField) => (error?.field === field ? error.message : null);
  const canStart = !busy && chosenCli !== '';

  const start = async () => {
    setBusy(true);
    setError(null);
    try {
      const created = await startWithConfirms(
        (flags) =>
          continueProject(project.slug, {
            cli: chosenCli,
            ...(request.trim() ? { request: request.trim() } : {}),
            ...(baseRef ? { base_ref: baseRef } : {}),
            ...(publish && !approved ? { publish: true } : {}),
            ...(chosenModel ? { model: chosenModel } : {}),
            ...flags,
          }),
        confirm,
      );
      if (!created) return;
      saveLastCli(chosenCli);
      onStarted();
    } catch (err) {
      const field = startErrorField(err);
      setError({ field, message: EXTERNAL_ERROR_MESSAGES[errorCode(err) ?? ''] ?? projectErrorMessage(err, 'Lavoro non avviato') });
    } finally {
      setBusy(false);
    }
  };

  return createPortal(
    <div className="fixed inset-0 z-[60] flex items-center justify-center p-3 bg-black/60 backdrop-blur-xs" onClick={() => !busy && onClose()}>
      <div
        ref={ref}
        role="dialog"
        aria-modal="true"
        aria-labelledby={`${id}-title`}
        onClick={(e) => e.stopPropagation()}
        className="w-full max-w-md max-h-full overflow-y-auto rounded-xl border border-border bg-panel p-4 shadow-xl stack-y-3"
      >
        <ConfirmDialog {...dialog} />
        <div className="flex items-center justify-between gap-2">
          <h2 id={`${id}-title`} className="text-sm font-semibold text-fg">
            Continua con un agente
          </h2>
          <button
            ref={clis.length === 0 ? focusRef : undefined}
            type="button"
            onClick={onClose}
            disabled={busy}
            aria-label="Chiudi"
            className="p-1.5 rounded-lg text-fg-muted hover:text-fg hover:bg-panel-hover cursor-pointer disabled:opacity-50"
          >
            <X size={16} aria-hidden="true" />
          </button>
        </div>
        <p className="text-xs text-fg-muted font-mono [overflow-wrap:anywhere]">{project.code_repo}</p>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (canStart) void start();
          }}
          className="stack-y-3"
        >
          <CliField clis={clis} value={chosenCli} onChange={setCli} disabled={busy} error={errorFor('cli')} />
          {local && <ModelField models={models} value={chosenModel} onChange={setModel} disabled={busy} error={errorFor('model')} />}
          <div className="stack-y-1">
            <label htmlFor={`${id}-request`} className={labelClass}>
              Richiesta
            </label>
            <textarea
              id={`${id}-request`}
              value={request}
              onChange={(e) => setRequest(e.target.value)}
              disabled={busy}
              rows={3}
              maxLength={EXTERNAL_REQUEST_MAX}
              className={`${inputClass} resize-y`}
            />
          </div>
          <BaseField options={options} value={base} onChange={setPicked} branches={branches} disabled={busy} error={errorFor('base')} />
          <PublishField approved={approved} checked={publish} onChange={setPublish} disabled={busy} />
          <FieldError>{errorFor('repo') ?? errorFor('form')}</FieldError>
          <div className="flex flex-wrap items-center justify-end gap-2">
            <button type="button" onClick={onClose} disabled={busy} className={secondaryButtonClass}>
              Annulla
            </button>
            <button ref={clis.length > 0 ? focusRef : undefined} type="submit" disabled={!canStart} className={saveButtonClass}>
              {busy ? <Loader2 size={12} className="animate-spin" aria-hidden="true" /> : <Play size={12} aria-hidden="true" />} Avvia
            </button>
          </div>
        </form>
      </div>
    </div>,
    document.body,
  );
};
