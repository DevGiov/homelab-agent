import React, { useCallback, useEffect, useState } from 'react';
import { Trash2 } from 'lucide-react';
import { deleteCallRecordings, getCallRecordings, type CallRecordingsSummary } from '../../../api/voice';
import { useConfirm } from '../../../hooks/useConfirm';
import type { Notify } from '../../../hooks/useFeedback';
import { clock } from '../../../utils/clock';
import { formatApiError } from '../../../utils/error';
import { ConfirmDialog } from '../../ConfirmDialog';
import { secondaryButtonClass } from '../channels/channelStyles';

const when = (iso: string) => new Date(iso).toLocaleString('it', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' });

/** Le frasi delle chiamate conservate ora: quante, quanto durano, quando scade la prima, e «Cancella ora».
 * `saved`: il valore salvato dell'opzione, che spegnendosi le cancella. Senza frasi non si mostra nulla. */
export const CallRecordings: React.FC<{ saved: string; notify: Notify }> = ({ saved, notify }) => {
  const [kept, setKept] = useState<CallRecordingsSummary | null>(null);
  const [busy, setBusy] = useState(false);
  const { confirm, dialog } = useConfirm();

  const load = useCallback(async () => {
    try {
      setKept(await getCallRecordings());
    } catch (err) {
      notify('error', `Audio conservato non letto: ${formatApiError(err)}`);
    }
  }, [notify]);

  useEffect(() => {
    void load();
  }, [load, saved]);

  const erase = async () => {
    if (!(await confirm({ message: 'Cancellare subito l\'audio conservato delle chiamate? Non si può recuperare.', confirmLabel: 'Cancella' }))) return;
    setBusy(true);
    try {
      await deleteCallRecordings();
      notify('success', 'Audio delle chiamate cancellato.');
      await load();
    } catch (err) {
      notify('error', `Audio non cancellato: ${formatApiError(err)}`);
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      {kept && kept.count > 0 && (
        <div className="flex flex-wrap items-center gap-2" data-testid="call-recordings">
          <p className="text-xs text-fg-muted min-w-0 flex-1 basis-40">
            {kept.count === 1 ? '1 frase conservata' : `${kept.count} frasi conservate`}, {clock(Math.round(kept.seconds))} di audio in tutto.
            {kept.next_expiry && ` La prima scade il ${when(kept.next_expiry)}.`}
          </p>
          <button type="button" onClick={() => void erase()} disabled={busy} className={secondaryButtonClass}>
            <Trash2 size={12} aria-hidden="true" /> Cancella ora
          </button>
        </div>
      )}
      <ConfirmDialog {...dialog} />
    </>
  );
};
