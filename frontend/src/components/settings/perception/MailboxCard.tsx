import React, { useId, useState } from 'react';
import { Loader2 } from 'lucide-react';
import { changeMailbox, checkMailbox, type Mailbox, type MailboxChanges } from '../../../api/perception';
import { formatApiError } from '../../../utils/error';
import { relativeTime } from '../../../utils/relativeTime';
import { Toggle } from '../../Toggle';
import { touchButtonClass, touchFieldClass, touchPrimaryClass, touchToggleClass } from '../touchStyles';

interface MailboxCardProps {
  mailbox: Mailbox;
  /** La percezione è accesa: a spenta la posta non si legge. */
  listening: boolean;
  onChanged: (mailbox: Mailbox) => void;
}

/** Una casella: se si legge, quale cartella, com'è andata l'ultima volta. */
export const MailboxCard: React.FC<MailboxCardProps> = ({ mailbox, listening, onChanged }) => {
  const id = useId();
  const [busy, setBusy] = useState(false);
  const [checking, setChecking] = useState(false);
  const [folder, setFolder] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const { integration_id: box, name } = mailbox;

  /** True se è andata: l'errore di una richiesta rifiutata resta sulla card. */
  const run = async (request: () => Promise<Mailbox>) => {
    setBusy(true);
    setError(null);
    try {
      onChanged(await request());
      return true;
    } catch (err) {
      setError(formatApiError(err));
      return false;
    } finally {
      setBusy(false);
    }
  };
  const change = (changes: MailboxChanges) => run(() => changeMailbox(box, changes));

  const saveFolder = async () => {
    if (await change({ folder: folder ?? mailbox.folder })) setFolder(null);
  };

  const check = async () => {
    setChecking(true);
    await run(() => checkMailbox(box));
    setChecking(false);
  };

  const read = mailbox.checked_at ? relativeTime(mailbox.checked_at) : null;
  const { counts } = mailbox;

  return (
    <li data-testid={`mailbox-${box}`} className="rounded-xl border border-border bg-panel/60 p-3 stack-y-3">
      <div className="flex items-start justify-between gap-4">
        <div className="min-w-0 text-xs">
          <p className="font-semibold text-fg [overflow-wrap:anywhere]">{name}</p>
          <p className="text-fg-muted">{read ? `Ultima lettura ${read}` : 'Non è ancora stata letta'}</p>
        </div>
        <div className="pt-2 pr-2 shrink-0">
          <Toggle
            checked={mailbox.enabled}
            onChange={(enabled) => void change({ enabled })}
            disabled={busy}
            label={`Leggi: ${name}`}
            className={touchToggleClass}
          />
        </div>
      </div>

      {mailbox.error && (
        <p role="alert" className="text-xs text-rose-400 [overflow-wrap:anywhere]">Ultima lettura non riuscita: {mailbox.error}</p>
      )}

      <div className="stack-y-1">
        <label htmlFor={`${id}-folder`} className="text-xs font-semibold text-fg">Cartella</label>
        <div className="flex flex-wrap gap-2">
          <input
            id={`${id}-folder`}
            value={folder ?? mailbox.folder}
            onChange={(e) => setFolder(e.target.value)}
            className={`${touchFieldClass} flex-1 min-w-32`}
          />
          {folder !== null && folder.trim() !== mailbox.folder && (
            <button type="button" onClick={saveFolder} disabled={busy} className={touchPrimaryClass}>
              Salva la cartella
            </button>
          )}
        </div>
      </div>

      <label className="flex items-start gap-2 min-h-10 text-xs text-fg-muted cursor-pointer">
        <input
          type="checkbox"
          checked={mailbox.include_bulk}
          disabled={busy}
          onChange={(e) => void change({ include_bulk: e.target.checked })}
          className="mt-0.5 rounded-sm border-border cursor-pointer"
        />
        Leggi anche newsletter e invii massivi
      </label>

      {error && <p role="alert" className="text-xs text-rose-400 [overflow-wrap:anywhere]">{error}</p>}

      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-xs text-fg-muted">
          Messaggi letti: {counts.read} · invii massivi saltati: {counts.bulk} · proposte: {counts.proposals}
        </p>
        {mailbox.enabled && (
          <button type="button" onClick={check} disabled={busy || !listening} className={touchButtonClass}>
            {checking && <Loader2 size={14} className="animate-spin" aria-hidden="true" />}
            {checking ? 'Lettura...' : 'Controlla adesso'}
          </button>
        )}
      </div>
    </li>
  );
};
