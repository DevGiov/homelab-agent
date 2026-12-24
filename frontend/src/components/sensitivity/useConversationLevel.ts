import { useCallback, useState } from 'react';
import { setThreadSensitivity } from '../../api/threads';
import { useConversationChoices, type ConversationChoices } from '../../hooks/useConversationChoices';
import type { ConfirmRequest } from '../ConfirmDialog';
import { compareLabels, LABEL_NAMES, type SensitivityLevel } from '../../utils/sensitivity';

/**
 * Livello minimo della conversazione. Per una chat già salvata il cambio va subito al backend; per una chat nuova parte
 * con il primo messaggio. Abbassarlo chiede conferma: i messaggi successivi potranno uscire verso destinazioni che
 * prima non li ricevevano. La scelta segue la sua conversazione (useConversationChoices), e solo quella.
 */
export function useConversationLevel(threadId: string | null, savedLevel: SensitivityLevel | null,
                                     onSaved?: (level: SensitivityLevel) => void,
                                     /** In incognito il livello resta in questa pagina: non c'è una conversazione salvata. */
                                     incognito = false,
                                     choices?: ConversationChoices) {
  const ownChoices = useConversationChoices(threadId);
  const store = choices ?? ownChoices;
  const [pending, setPending] = useState<SensitivityLevel | null>(null);
  const [error, setError] = useState<string | null>(null);
  const level = store.get(threadId).level ?? savedLevel ?? 'public';

  const apply = useCallback(
    async (next: SensitivityLevel) => {
      setError(null);
      if (threadId && !incognito) {
        try {
          await setThreadSensitivity(threadId, next);
        } catch (err) {
          console.error('Livello della conversazione non salvato:', err);
          setError('Livello della conversazione non salvato: riprova.');
          return;
        }
        onSaved?.(next);
      }
      store.update(threadId, (c) => ({ ...c, level: next }));
    },
    [threadId, onSaved, incognito, store]
  );

  const requestChange = (next: SensitivityLevel) => {
    if (next === level) return;
    if (compareLabels(next, level) < 0) setPending(next);
    else void apply(next);
  };

  const confirmRequest: ConfirmRequest | null = pending
    ? {
        message:
          `Abbassare la conversazione da "${LABEL_NAMES[level]}" a "${LABEL_NAMES[pending]}"? I messaggi che scriverai da ` +
          'ora potranno andare a destinazioni che oggi non li ricevono (per esempio la ricerca web). Il cambio resta nell’audit.',
        confirmLabel: 'Abbassa',
      }
    : null;

  const answer = (confirmed: boolean) => {
    const next = pending;
    setPending(null);
    if (confirmed && next) void apply(next);
  };

  return { level, requestChange, confirmRequest, answer, error };
}
