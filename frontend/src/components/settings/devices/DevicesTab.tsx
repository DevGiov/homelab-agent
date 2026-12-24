import React, { useCallback, useEffect, useState } from 'react';
import { KeyRound, Loader2, Pencil, Plus, Trash2 } from 'lucide-react';
import { changeDevice, createDevice, deleteDevice, listDevices, newDeviceKey, type Device, type DeviceFields, type IssuedKey } from '../../../api/devices';
import { useConfirm } from '../../../hooks/useConfirm';
import { useFeedback } from '../../../hooks/useFeedback';
import { formatApiError } from '../../../utils/error';
import { relativeTime } from '../../../utils/relativeTime';
import { ConfirmDialog } from '../../ConfirmDialog';
import { Toggle } from '../../Toggle';
import { FeedbackLine } from '../FeedbackLine';
import { touchButtonClass, touchPrimaryClass, touchToggleClass } from '../touchStyles';
import { DeviceForm } from './DeviceForm';
import { CLEARANCES, KINDS, changedFields, labelOf } from './deviceLabels';
import { KeyDialog } from './KeyDialog';

/** «Dispositivi»: speaker, orologi, occhiali che parlano con l'agente, ognuno con la sua chiave. */
export const DevicesTab: React.FC = () => {
  const [devices, setDevices] = useState<Device[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  /** `'new'`: il modulo per aggiungere; un id: la modifica di quel dispositivo. */
  const [editing, setEditing] = useState<string | null>(null);
  // La chiave in chiaro sta solo qui, finché la sua finestra è aperta
  const [issued, setIssued] = useState<IssuedKey | null>(null);
  const { feedback, notify } = useFeedback();
  const { confirm, dialog } = useConfirm();

  const load = useCallback(async () => {
    try {
      setDevices(await listDevices());
      setLoadError(null);
    } catch (err) {
      setLoadError(formatApiError(err));
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  /** Una modifica: se non riesce lo dice, e l'elenco si rilegge comunque. */
  const run = async (action: () => Promise<void>, success?: string) => {
    setBusy(true);
    try {
      await action();
      if (success) notify('success', success);
    } catch (err) {
      notify('error', formatApiError(err));
    } finally {
      await load();
      setBusy(false);
    }
  };

  const add = (fields: DeviceFields) =>
    run(async () => {
      setIssued(await createDevice(fields));
      setEditing(null);
    });

  const save = (device: Device, fields: DeviceFields) => {
    const changes = changedFields(device, fields);
    if (Object.keys(changes).length === 0) {
      setEditing(null);
      return;
    }
    run(async () => {
      await changeDevice(device.id, changes);
      setEditing(null);
    }, 'Dispositivo salvato.');
  };

  const toggle = (device: Device, enabled: boolean) =>
    run(async () => {
      await changeDevice(device.id, { enabled });
    });

  const renew = async (device: Device) => {
    const confirmed = await confirm({
      message: `Nuova chiave per «${device.name}»? La chiamata in corso si chiude e la chiave di prima smette di funzionare: dovrai mettere quella nuova nel dispositivo.`,
      confirmLabel: 'Crea la nuova chiave',
    });
    if (confirmed) await run(async () => setIssued(await newDeviceKey(device.id)));
  };

  const remove = async (device: Device) => {
    const confirmed = await confirm({
      message: `Eliminare «${device.name}»? La chiamata in corso si chiude e la sua chiave smette di funzionare.`,
      confirmLabel: 'Elimina',
    });
    if (confirmed) await run(() => deleteDevice(device.id), 'Dispositivo eliminato.');
  };

  return (
    <div className="stack-y-3">
      <ConfirmDialog {...dialog} />
      {issued && <KeyDialog issued={issued} onClose={() => setIssued(null)} />}
      <p className="text-xs text-fg-muted leading-relaxed">
        Altoparlanti, orologi e occhiali che parlano con l'agente. Ognuno ha la sua chiave, che apre solo la chiamata e i
        messaggi: non le impostazioni.
      </p>
      <FeedbackLine feedback={feedback} />

      {loadError && (
        <div role="alert" className="rounded-lg border border-rose-800/60 bg-rose-950/40 p-2.5 text-xs text-rose-300 stack-y-2">
          <p className="[overflow-wrap:anywhere]">Dispositivi non caricati: {loadError}</p>
          <button type="button" onClick={load} className={touchButtonClass}>
            Riprova
          </button>
        </div>
      )}

      {!devices && !loadError && (
        <p className="flex items-center gap-2 text-xs text-fg-muted">
          <Loader2 size={13} className="animate-spin" aria-hidden="true" /> Caricamento...
        </p>
      )}

      {devices?.length === 0 && <p className="text-xs text-fg-muted">Non c'è ancora nessun dispositivo.</p>}

      {devices && devices.length > 0 && (
        <ul className="stack-y-2">
          {devices.map((device) =>
            editing === device.id ? (
              <li key={device.id}>
                <DeviceForm device={device} busy={busy} onSubmit={(fields) => save(device, fields)} onCancel={() => setEditing(null)} />
              </li>
            ) : (
              <li key={device.id} data-testid={`device-${device.id}`} className="rounded-xl border border-border bg-panel/60 p-3 stack-y-2">
                <div className="flex items-start justify-between gap-4">
                  <div className="min-w-0 text-xs">
                    <p className="font-semibold text-fg [overflow-wrap:anywhere]">{device.name}</p>
                    <p className="text-fg-muted [overflow-wrap:anywhere]">
                      {[device.room, labelOf(KINDS, device.kind)].filter(Boolean).join(' · ')}
                    </p>
                    <p className="text-fg-muted">Può dire: {labelOf(CLEARANCES, device.clearance).toLocaleLowerCase('it')}</p>
                    <p className="text-fg-muted">
                      {device.last_seen ? `Visto l'ultima volta ${relativeTime(device.last_seen)}` : 'Non si è ancora collegato'}
                      {!device.enabled && ' · spento'}
                    </p>
                  </div>
                  <div className="pt-2 pr-2 shrink-0">
                    <Toggle checked={device.enabled} onChange={(on) => toggle(device, on)} disabled={busy} label={`Acceso: ${device.name}`} className={touchToggleClass} />
                  </div>
                </div>
                <div className="flex flex-wrap gap-2">
                  <button type="button" onClick={() => setEditing(device.id)} aria-label={`Modifica ${device.name}`} className={touchButtonClass}>
                    <Pencil size={14} aria-hidden="true" /> Modifica
                  </button>
                  <button type="button" onClick={() => renew(device)} disabled={busy} aria-label={`Nuova chiave per ${device.name}`} className={touchButtonClass}>
                    <KeyRound size={14} aria-hidden="true" /> Nuova chiave
                  </button>
                  <button type="button" onClick={() => remove(device)} disabled={busy} aria-label={`Elimina ${device.name}`} className={touchButtonClass}>
                    <Trash2 size={14} aria-hidden="true" /> Elimina
                  </button>
                </div>
              </li>
            ),
          )}
        </ul>
      )}

      {editing === 'new' ? (
        <DeviceForm busy={busy} onSubmit={add} onCancel={() => setEditing(null)} />
      ) : (
        devices && (
          <button type="button" onClick={() => setEditing('new')} className={touchPrimaryClass}>
            <Plus size={14} aria-hidden="true" /> Aggiungi un dispositivo
          </button>
        )
      )}
    </div>
  );
};
