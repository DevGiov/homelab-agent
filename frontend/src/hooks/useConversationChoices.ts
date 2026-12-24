// Ciò che la pagina mostra di una conversazione e che il backend può non avere ancora: modalità di memoria e livello dei
// dati. Sta in App, così sopravvive al cambio di vista, e ogni invio lo porta con sé (docs/memory/CHAT_MODES_DESIGN.md).
import { useCallback, useLayoutEffect, useMemo, useRef, useState } from 'react';
import type { MemoryMode } from '../components/chat/memoryModes';
import type { SensitivityLevel } from '../utils/sensitivity';

/** Le modalità che una conversazione salvata tiene sul backend (l'incognito è del turno). */
export type SavedMode = Exclude<MemoryMode, 'incognito'>;
export const SAVED_MODES: SavedMode[] = ['isolated', 'clean'];

export interface Choice {
  isolated: boolean;
  clean: boolean;
  /** Solo nella conversazione nuova. */
  incognito: boolean;
  /** Le modalità che il backend ha di sicuro: solo queste una lettura può spegnere. */
  saved: Partial<Record<SavedMode, boolean>>;
  /** La pagina sa com'è la conversazione: scelta qui, o letta dal backend. */
  known: boolean;
  /** Nata in questa pagina, col primo turno forse ancora in corso: le modalità non si leggono. */
  born: boolean;
  level?: SensitivityLevel;
}

const EMPTY: Choice = { isolated: false, clean: false, incognito: false, saved: {}, known: false, born: false };
/** La conversazione nuova, che non ha ancora un id. */
const NEW = '';

/** Le protezioni che un invio deve portare. Solo quelle accese: un valore assente lascia ciò che il backend ha. */
export interface Protection {
  isolated?: true;
  clean?: true;
  sensitivity?: SensitivityLevel;
}

export interface ConversationChoices {
  get: (threadId: string | null) => Choice;
  update: (threadId: string | null, change: (choice: Choice) => Choice) => void;
  protectionOf: (threadId: string | null) => Protection;
  /** Un invio è arrivato: le modalità che portava ora le ha anche il backend. */
  delivered: (threadId: string, carried: { isolated?: boolean; clean?: boolean }) => void;
  /** Sta partendo il primo messaggio della conversazione nuova: il prossimo id è il suo. */
  markSent: () => void;
}

/** `threadId` è la conversazione aperta. L'oggetto restituito è sempre lo stesso: legge lo stato di adesso. */
export function useConversationChoices(threadId: string | null): ConversationChoices {
  const [, setChoices] = useState<Record<string, Choice>>({});
  const choices = useRef<Record<string, Choice>>({});
  const current = useRef(threadId);
  const sent = useRef(false);

  const commit = useCallback((next: Record<string, Choice>) => {
    choices.current = next;
    setChoices(next);
  }, []);

  // Prima degli effetti che leggono le modalità: la scelta della conversazione nuova passa al suo id, o si butta
  useLayoutEffect(() => {
    const previous = current.current;
    if (previous === threadId) return;
    const birth = previous === null && sent.current;
    current.current = threadId;
    sent.current = false;
    const { [NEW]: draft, ...rest } = choices.current;
    if (birth && threadId) rest[threadId] = { ...(draft ?? EMPTY), incognito: false, known: true, born: true };
    if (draft || birth) commit(rest);
  }, [threadId, commit]);

  const fixed = useMemo(() => {
    const get = (id: string | null) => choices.current[id ?? NEW] ?? EMPTY;
    const update: ConversationChoices['update'] = (id, change) => {
      const before = get(id);
      const next = change(before);
      if (next !== before) commit({ ...choices.current, [id ?? NEW]: next });
    };
    return {
      get,
      update,
      protectionOf: (id: string | null): Protection => {
        const { isolated, clean, level } = get(id);
        return {
          ...(isolated ? { isolated: true as const } : {}),
          ...(clean ? { clean: true as const } : {}),
          ...(level && level !== 'public' ? { sensitivity: level } : {}),
        };
      },
      delivered: (id: string, carried: { isolated?: boolean; clean?: boolean }) =>
        update(id, (choice) => {
          const arrived = SAVED_MODES.filter((m) => carried[m] && choice[m] && !choice.saved[m]);
          if (arrived.length === 0) return choice;
          return { ...choice, saved: { ...choice.saved, ...Object.fromEntries(arrived.map((m) => [m, true])) } };
        }),
      markSent: () => {
        if (current.current === null) sent.current = true;
      },
    };
  }, [commit]);

  return fixed;
}
