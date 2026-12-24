import { useCallback, useEffect, useRef, useState } from 'react';
import { getThreadModes, setThreadModes, type ThreadModesChange } from '../api/threads';
import type { ConfirmRequest } from '../components/ConfirmDialog';
import type { MemoryControls } from '../components/chat/MemorySwitches';
import type { MemoryMode, ModeFlags } from '../components/chat/memoryModes';
import { formatApiError } from '../utils/error';
import type { Notify } from './useFeedback';

const NORMAL: ModeFlags = { isolated: false, clean: false, incognito: false };

interface Saved {
  threadId: string;
  isolated: boolean;
  clean: boolean;
}

/** La conferma aperta: accendere Isolata con cose già in memoria, o spegnerla. */
interface Pending {
  threadId: string;
  isolate: boolean;
  remembered: number;
}

interface Options {
  /** La conversazione aperta è in incognito (useChat). */
  incognitoThread: boolean;
  isLoading: boolean;
  notify: Notify;
  /** Il backend ha salvato un cambio: l'elenco delle conversazioni va riletto. */
  onSaved?: () => void;
}

/**
 * Le modalità di memoria della conversazione aperta. In una nuova sono una scelta della pagina, che parte con il primo
 * messaggio e torna normale passando a un'altra conversazione. In una salvata si leggono e si cambiano sul backend.
 */
export function useConversationModes(threadId: string | null, { incognitoThread, isLoading, notify, onSaved }: Options) {
  const [draft, setDraft] = useState<ModeFlags>(NORMAL);
  const [saved, setSaved] = useState<Saved | null>(null);
  const [pending, setPending] = useState<Pending | null>(null);
  const current = useRef(threadId);
  current.current = threadId;
  // Il primo messaggio della conversazione nuova è partito: il prossimo id è il suo
  const sent = useRef(false);
  // La conversazione appena nata: le modalità si rileggono a turno finito, quando il backend le ha salvate di sicuro
  const born = useRef<string | null>(null);
  const busy = useRef(false);
  // Un cambio rende vecchia una lettura partita prima
  const version = useRef(0);

  const previousThread = useRef(threadId);
  useEffect(() => {
    if (previousThread.current === threadId) return;
    const isBirth = previousThread.current === null && threadId !== null && sent.current;
    previousThread.current = threadId;
    sent.current = false;
    born.current = isBirth ? threadId : null;
    if (isBirth) setSaved({ threadId, isolated: draft.isolated, clean: draft.clean });
    setDraft(NORMAL);
    setPending(null);
  }, [threadId]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!threadId || incognitoThread || (isLoading && born.current === threadId)) return;
    const asked = ++version.current;
    getThreadModes(threadId).then(
      ({ isolated, clean }) => {
        if (version.current === asked && current.current === threadId) setSaved({ threadId, isolated, clean });
      },
      // Gli interruttori restano fermi: non si sa cosa mostrare
      (err) => console.warn('Modalità della conversazione non lette:', err),
    );
  }, [threadId, incognitoThread, isLoading]);

  const incognito = threadId ? incognitoThread : draft.incognito;
  const known = threadId && saved?.threadId === threadId ? saved : null;
  const chosen = threadId ? known ?? NORMAL : draft;
  const flags: ModeFlags = incognito
    ? { isolated: true, clean: true, incognito }
    : { isolated: chosen.isolated, clean: chosen.clean, incognito };

  const locked: MemoryControls['locked'] = {};
  if (incognito) locked.isolated = locked.clean = '';
  else if (threadId && !known) locked.isolated = locked.clean = 'Stato della conversazione non ancora letto.';
  if (threadId) {
    locked.incognito = incognitoThread
      ? 'Per uscire, apri una nuova conversazione.'
      : 'Si sceglie solo in una conversazione nuova, prima del primo messaggio.';
  }

  /** Cambio su una conversazione salvata: subito in pagina, e indietro se il backend non lo salva. */
  const patch = useCallback(
    async (change: ThreadModesChange) => {
      const before = saved;
      if (!before) return;
      busy.current = true;
      version.current++;
      setSaved({ threadId: before.threadId, isolated: change.isolated ?? before.isolated, clean: change.clean ?? before.clean });
      try {
        const result = await setThreadModes(before.threadId, change);
        if (current.current === before.threadId) setSaved({ threadId: before.threadId, isolated: result.isolated, clean: result.clean });
        if (result.forgotten) notify('success', `Elementi dimenticati: ${result.forgotten}.`);
        onSaved?.();
      } catch (err) {
        if (current.current === before.threadId) setSaved(before);
        notify('error', `Modalità non salvata: ${formatApiError(err)}`);
      } finally {
        busy.current = false;
      }
    },
    [saved, notify, onSaved],
  );

  const toggle = async (mode: MemoryMode, on: boolean) => {
    if (locked[mode] !== undefined) return;
    if (!threadId) {
      setDraft((d) => ({ ...d, [mode]: on }));
      return;
    }
    if (mode === 'incognito' || busy.current) return;
    if (mode === 'clean') return patch({ clean: on });
    if (!on) return setPending({ threadId, isolate: false, remembered: 0 });
    // Prima di isolare si chiede quanto di questa chat è già in memoria
    busy.current = true;
    let remembered: number;
    try {
      remembered = (await getThreadModes(threadId)).remembered;
    } catch (err) {
      notify('error', `Modalità non salvata: ${formatApiError(err)}`);
      return;
    } finally {
      busy.current = false;
    }
    if (current.current !== threadId) return;
    if (remembered > 0) setPending({ threadId, isolate: true, remembered });
    else await patch({ isolated: true });
  };

  const open = pending && pending.threadId === threadId ? pending : null;
  const request: ConfirmRequest | null = !open
    ? null
    : open.isolate
      ? { message: `In memoria ci sono ${open.remembered} elementi presi da questa chat`, confirmLabel: 'Dimenticali', extraLabel: 'Tienili' }
      : { message: 'La memoria potrà leggere anche i messaggi già scritti', confirmLabel: 'Rendi normale' };

  const answer = (confirmed: boolean) => {
    setPending(null);
    if (confirmed && open) void patch(open.isolate ? { isolated: true, forget: true } : { isolated: false });
  };
  const keep = () => {
    setPending(null);
    if (open) void patch({ isolated: true });
  };

  const controls: MemoryControls = { ...flags, locked, toggle: (mode, on) => void toggle(mode, on) };

  return {
    controls,
    dialog: { request, onAnswer: answer, onExtra: keep },
    /** Cosa mettere nell'invio: in una conversazione salvata le modalità stanno già sul backend. */
    sendModes: () => ({
      incognito,
      ...(!threadId && !incognito && draft.isolated ? { isolated: true } : {}),
      ...(!threadId && !incognito && draft.clean ? { clean: true } : {}),
    }),
    markSent: () => {
      if (!threadId) sent.current = true;
    },
  };
}
