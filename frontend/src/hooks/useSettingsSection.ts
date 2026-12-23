import { useCallback, useEffect, useState } from 'react';
import { getSection, patchSection, resetSection, type SettingField, type SettingsSectionName } from '../api/settings';
import { formatApiError } from '../utils/error';
import { settingsErrorMessage } from '../utils/settingsErrors';
import type { Notify } from './useFeedback';

/** Una sezione delle impostazioni con soli campi di testo e numeri: i valori del server, la bozza (testo) e come salvarla. */
export function useSettingsSection<T extends object>(section: SettingsSectionName, notify: Notify) {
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

  const run = async (call: () => Promise<T>, success: string, forget: (d: Record<string, string>) => Record<string, string>) => {
    setBusy(true);
    try {
      setSettings(await call());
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
    save: () => run(() => patchSection<T>(section, { fields: Object.fromEntries(changed.map((k) => [k, typed(k)])) }), 'Impostazioni salvate.', () => ({})),
    resetField: (key: string) =>
      run(() => patchSection<T>(section, { fields: { [key]: null } }), 'Il campo è tornato al valore del .env.', (d) => Object.fromEntries(Object.entries(d).filter(([k]) => k !== key))),
    resetAll: () => run(() => resetSection<T>(section), 'Impostazioni ripristinate al .env.', () => ({})),
  };
}

