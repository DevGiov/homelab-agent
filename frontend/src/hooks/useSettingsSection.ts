import { useCallback, useEffect, useState } from 'react';
import { getSection, patchSection, resetSection, type SettingField, type SettingsSectionName } from '../api/settings';
import { confirmedPatch } from '../utils/confirmedPatch';
import { formatApiError } from '../utils/error';
import { settingsErrorMessage } from '../utils/settingsErrors';
import type { Confirm } from './useConfirm';
import type { Notify } from './useFeedback';

/** Una sezione delle impostazioni: i valori del server, la bozza dei campi di testo e numeri e come salvarla. Con
 * `confirm` i cambi che il backend vuole confermati (409 `confirm_required`) chiedono conferma. */
export function useSettingsSection<T extends object>(section: SettingsSectionName, notify: Notify, confirm?: Confirm) {
  const [settings, setSettings] = useState<T | null>(null);
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      setSettings(await getSection<T>(section));
    } catch (err) {
      notify('error', `Impostazioni non caricate: ${formatApiError(err)}`);
    }
  }, [notify, section]);

  useEffect(() => {
    load();
  }, [load]);

  const saved = (key: string) => (settings as Record<string, SettingField<string | number>> | null)?.[key];
  const changed = Object.keys(draft).filter((k) => draft[k].trim() !== String(saved(k)?.value ?? ''));
  const typed = (key: string) => (typeof saved(key)?.value === 'number' ? Number(draft[key]) : draft[key].trim());

  const patch = (fields: object): Promise<T | null> =>
    confirm
      ? confirmedPatch((confirmed) => patchSection<T>(section, { fields, ...(confirmed && { confirm: true }) }), confirm)
      : patchSection<T>(section, { fields });

  const run = async (call: () => Promise<T | null>, success: string, forget: (d: Record<string, string>) => Record<string, string>) => {
    setBusy(true);
    try {
      const next = await call();
      if (next === null) return;
      setSettings(next);
      setDraft(forget);
      notify('success', success);
    } catch (err) {
      notify('error', settingsErrorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  return {
    settings,
    busy,
    dirty: changed.length > 0,
    valueOf: (key: string) => draft[key] ?? String(saved(key)?.value ?? ''),
    sourceOf: (key: string) => saved(key)?.source ?? 'default',
    change: (key: string, value: string) => setDraft((d) => ({ ...d, [key]: value })),
    /** I campi di testo e numeri cambiati nella bozza. */
    changed,
    reload: load,
    save: () => run(() => patch(Object.fromEntries(changed.map((k) => [k, typed(k)]))), 'Impostazioni salvate.', () => ({})),
    /** Un valore salvato subito, fuori dalla bozza (un interruttore). */
    saveNow: (key: string, value: boolean, success: string) => run(() => patch({ [key]: value }), success, (d) => d),
    resetField: (key: string) =>
      run(() => patch({ [key]: null }), 'Il campo è tornato al valore del .env.', (d) => Object.fromEntries(Object.entries(d).filter(([k]) => k !== key))),
    resetAll: () => run(() => resetSection<T>(section), 'Impostazioni ripristinate al .env.', () => ({})),
  };
}

