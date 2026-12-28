import React, { useCallback, useEffect, useId, useState } from 'react';
import { KeyRound, Trash2 } from 'lucide-react';
import { createKey, listKeys, NAME_MAX, revokeKey, type AccessKey, type NewKey } from '../../../api/auth';
import { useConfirm } from '../../../hooks/useConfirm';
import type { Notify } from '../../../hooks/useFeedback';
import { formatApiError } from '../../../utils/error';
import { relativeTime } from '../../../utils/relativeTime';
import { ConfirmDialog } from '../../ConfirmDialog';
import { touchButtonClass, touchFieldClass, touchPrimaryClass } from '../touchStyles';
import { NewKeyDialog } from './NewKeyDialog';

/** Le chiavi con nome per gli script e gli altri programmi. */
export const KeyList: React.FC<{ revision: number; notify: Notify; onCount: (count: number) => void }> = ({ revision, notify, onCount }) => {
  const id = useId();
  const [keys, setKeys] = useState<AccessKey[] | null>(null);
  const [name, setName] = useState('');
  const [busy, setBusy] = useState(false);
  // Il valore in chiaro sta solo qui, finché la sua finestra è aperta
  const [issued, setIssued] = useState<NewKey | null>(null);
  const { confirm, dialog } = useConfirm();

  const load = useCallback(async () => {
    try {
      const next = await listKeys();
      setKeys(next);
      onCount(next.length);
    } catch (err) {
      notify('error', `Chiavi non caricate: ${formatApiError(err)}`);
    }
  }, [notify, onCount]);

  useEffect(() => {
    load();
  }, [load, revision]);

  const run = async (action: () => Promise<void>) => {
    setBusy(true);
    try {
      await action();
    } catch (err) {
      notify('error', formatApiError(err));
    } finally {
      await load();
      setBusy(false);
    }
  };

  const create = (e: React.FormEvent) => {
    e.preventDefault();
    if (busy || !name.trim()) return;
    run(async () => {
      setIssued(await createKey(name.trim()));
      setName('');
    });
  };

  const revoke = async (key: AccessKey) => {
    const confirmed = await confirm({
      message: `Revocare «${key.name}»? Gli script che la usano smettono di funzionare.`,
      confirmLabel: 'Revoca',
    });
    if (!confirmed) return;
    await run(async () => {
      await revokeKey(key.id);
      notify('success', 'Chiave revocata.');
    });
  };

  return (
    <section aria-label="Chiavi per gli script" className="stack-y-2">
      <ConfirmDialog {...dialog} />
      {issued && <NewKeyDialog issued={issued} onClose={() => setIssued(null)} />}
      <h3 className="text-xs font-semibold text-fg">Chiavi per gli script</h3>
      <p className="text-xs text-fg-muted leading-snug">
        Uno script o un altro programma entra con una chiave sua, nell'intestazione <code className="font-mono">X-API-Key</code>.
      </p>
      {keys?.length === 0 && <p className="text-xs text-fg-muted">Non c'è ancora nessuna chiave.</p>}
      <ul className="stack-y-2">
        {keys?.map((key) => (
          <li key={key.id} data-testid={`key-${key.id}`} className="flex items-center justify-between gap-3 rounded-xl border border-border bg-panel/60 p-3">
            <div className="min-w-0 text-xs">
              <p className="font-semibold text-fg [overflow-wrap:anywhere]">{key.name}</p>
              <p className="text-fg-muted">{key.last_used_at ? `Usata ${relativeTime(key.last_used_at)}` : 'Mai usata'}</p>
            </div>
            <button type="button" onClick={() => revoke(key)} disabled={busy} aria-label={`Revoca ${key.name}`} className={`${touchButtonClass} shrink-0`}>
              <Trash2 size={14} aria-hidden="true" /> Revoca
            </button>
          </li>
        ))}
      </ul>
      <form onSubmit={create} className="flex flex-wrap items-end gap-2">
        <div className="min-w-0 flex-1 basis-40 stack-y-1">
          <label htmlFor={`${id}-name`} className="text-xs font-medium text-fg-muted">
            Nome della chiave
          </label>
          <input
            id={`${id}-name`}
            type="text"
            autoComplete="off"
            maxLength={NAME_MAX}
            value={name}
            onChange={(e) => setName(e.target.value)}
            className={touchFieldClass}
          />
        </div>
        <button type="submit" disabled={busy || !name.trim()} className={touchPrimaryClass}>
          <KeyRound size={14} aria-hidden="true" /> Crea chiave
        </button>
      </form>
    </section>
  );
};
