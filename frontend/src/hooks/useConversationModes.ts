import { useCallback, useEffect, useRef, useState } from 'react';
import { errorCode } from '../api/http';
import { getThreadModes, setThreadModes, type ThreadModesChange } from '../api/threads';
import type { ConfirmRequest } from '../components/ConfirmDialog';
import type { MemoryControls } from '../components/chat/MemorySwitches';
import { MODE_NAMES, type MemoryMode, type ModeFlags } from '../components/chat/memoryModes';
import { formatApiError } from '../utils/error';
import { SAVED_MODES, type Choice, type ConversationChoices, type SavedMode } from './useConversationChoices';
import type { Notify } from './useFeedback';

/** La conferma aperta: accendere Isolata con cose già in memoria, o spegnerla. */
interface Pending {
  threadId: string;
  isolate: boolean;
  remembered: number;
}

/**
 * La pagina e ciò che il backend ha letto o salvato. Il backend può sempre accendere; spegnere solo ciò che aveva: una
 * scelta che non gli è mai arrivata (il primo invio è fallito) resta, e parte col prossimo. `news`: cosa la pagina
 * mostrava di diverso.
 */
function reconcile(choice: Choice, server: Record<SavedMode, boolean>): { next: Choice; news: string[] } {
  const next: Choice = { ...choice, saved: { ...choice.saved }, known: true, born: false };
  const news: string[] = [];
  for (const mode of SAVED_MODES) {
    if (server[mode]) {
      if (choice.known && !choice[mode]) news.push(`Il server dice che ora questa chat è ${MODE_NAMES[mode]}.`);
      next[mode] = true;
      next.saved[mode] = true;
    } else if (choice[mode] && choice.saved[mode]) {
      news.push(`Il server dice che questa chat non è più ${MODE_NAMES[mode]}: è stata cambiata altrove.`);
      next[mode] = false;
      next.saved[mode] = false;
    }
  }
  return { next, news };
}

interface Options {
  choices: ConversationChoices;
  /** La conversazione aperta è in incognito (useChat). */
  incognitoThread: boolean;
  isLoading: boolean;
  inCall: boolean;
  /** Di questa conversazione la pagina non sa ancora se esiste. */
  unverified: boolean;
  notify: Notify;
  /** Il backend ha cambiato o detto qualcosa di nuovo: l'elenco delle conversazioni va riletto. */
  onSaved?: () => void;
}

/**
 * Le modalità di memoria della conversazione aperta. In una nuova sono una scelta della pagina, che parte con il primo
 * messaggio e torna normale passando a un'altra conversazione. In una salvata si leggono e si cambiano sul backend.
 * Ciò che si mostra è ciò che il prossimo invio porta.
 */
export function useConversationModes(threadId: string | null, { choices, incognitoThread, isLoading, inCall, unverified, notify, onSaved }: Options) {
  const [pending, setPending] = useState<Pending | null>(null);
  const [notice, setNotice] = useState<{ threadId: string; text: string } | null>(null);
  const current = useRef(threadId);
  current.current = threadId;
  const busy = useRef(false);
  // Un cambio rende vecchia una lettura partita prima
  const version = useRef(0);
  const onSavedRef = useRef(onSaved);
  onSavedRef.current = onSaved;

  useEffect(() => setPending(null), [threadId]);

  const adopt = useCallback(
    (id: string, server: Record<SavedMode, boolean>) => {
      let news: string[] = [];
      choices.update(id, (choice) => {
        const result = reconcile(choice, server);
        news = result.news;
        return result.next;
      });
      if (news.length === 0) return;
      setNotice({ threadId: id, text: news.join(' ') });
      onSavedRef.current?.();
    },
    [choices],
  );

  useEffect(() => {
    if (!threadId || incognitoThread || (isLoading && choices.get(threadId).born)) return;
    const asked = ++version.current;
    getThreadModes(threadId).then(
      (server) => {
        if (version.current === asked && current.current === threadId) adopt(threadId, server);
      },
      // Resta ciò che la pagina sa; se non sa nulla gli interruttori restano fermi
      (err) => console.warn('Modalità della conversazione non lette:', err),
    );
  }, [threadId, incognitoThread, isLoading, choices, adopt]);

  const choice = choices.get(threadId);
  const incognito = threadId ? incognitoThread : choice.incognito;
  const flags: ModeFlags = incognito
    ? { isolated: true, clean: true, incognito }
    : { isolated: choice.isolated, clean: choice.clean, incognito };

  const locked: MemoryControls['locked'] = {};
  if (unverified) locked.isolated = locked.clean = locked.incognito = 'Sto controllando la conversazione.';
  // La chiamata di una chat nuova è già partita con le modalità di adesso
  else if (inCall && !threadId) locked.isolated = locked.clean = locked.incognito = 'Si cambia a chiamata finita.';
  else {
    if (incognito) locked.isolated = locked.clean = '';
    else if (threadId && !choice.known) locked.isolated = locked.clean = 'Stato della conversazione non ancora letto.';
    if (threadId) {
      locked.incognito = incognitoThread
        ? 'Per uscire, apri una nuova conversazione.'
        : 'Si sceglie solo in una conversazione nuova, prima del primo messaggio.';
    }
  }

  /** Cambio su una conversazione che ha un id: subito in pagina, e indietro se il backend lo rifiuta. */
  const patch = async (id: string, change: ThreadModesChange) => {
    const before = choices.get(id);
    const changed = SAVED_MODES.filter((m) => change[m] !== undefined);
    const of = (value: (mode: SavedMode) => boolean) => Object.fromEntries(changed.map((m) => [m, value(m)])) as Partial<Record<SavedMode, boolean>>;
    const wanted = of((m) => change[m] === true);
    const set = (values: Partial<Record<SavedMode, boolean>>, saved: Partial<Record<SavedMode, boolean>> = {}) =>
      choices.update(id, (c) => ({ ...c, ...values, saved: { ...c.saved, ...saved } }));
    busy.current = true;
    version.current++;
    set(wanted);
    try {
      const result = await setThreadModes(id, change);
      version.current++;
      set(wanted, wanted);
      adopt(id, result);
      if (result.forgotten) notify('success', `Elementi dimenticati: ${result.forgotten}.`);
      onSaved?.();
    } catch (err) {
      version.current++;
      // Il backend non ha ancora la conversazione (il primo invio non è arrivato): resta una scelta della pagina, che parte
      // col prossimo messaggio. In chiamata no: le sue frasi non la porterebbero
      if (errorCode(err) === 'no_conversation' && !inCall) set({}, of(() => false));
      else {
        set(of((m) => before[m]));
        notify('error', `Modalità non salvata: ${formatApiError(err)}`);
      }
    } finally {
      busy.current = false;
    }
  };

  const toggle = async (mode: MemoryMode, on: boolean) => {
    if (locked[mode] !== undefined) return;
    if (!threadId) {
      choices.update(null, (c) => ({ ...c, [mode]: on }));
      return;
    }
    if (mode === 'incognito' || busy.current) return;
    if (mode === 'clean') return patch(threadId, { clean: on });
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
    else await patch(threadId, { isolated: true });
  };

  const open = pending && pending.threadId === threadId ? pending : null;
  const request: ConfirmRequest | null = !open
    ? null
    : open.isolate
      ? { message: `In memoria ci sono ${open.remembered} elementi presi da questa chat`, confirmLabel: 'Dimenticali', extraLabel: 'Tienili' }
      : { message: 'La memoria potrà leggere anche i messaggi già scritti', confirmLabel: 'Rendi normale' };

  const answer = (confirmed: boolean) => {
    setPending(null);
    if (confirmed && open) void patch(open.threadId, open.isolate ? { isolated: true, forget: true } : { isolated: false });
  };
  const keep = () => {
    setPending(null);
    if (open) void patch(open.threadId, { isolated: true });
  };

  const controls: MemoryControls = { ...flags, locked, toggle: (mode, on) => void toggle(mode, on) };

  return {
    controls,
    dialog: { request, onAnswer: answer, onExtra: keep },
    /** Ciò che il backend ha detto di diverso da quanto la pagina mostrava. */
    notice: notice && notice.threadId === threadId ? notice.text : null,
    clearNotice: () => setNotice(null),
    /** Cosa mettere nell'invio: le modalità che la pagina mostra, anche per una conversazione che ha già un id. */
    sendModes: () => {
      const now = choices.get(threadId);
      const private_ = threadId ? incognitoThread : now.incognito;
      return {
        incognito: private_,
        ...(!private_ && now.isolated ? { isolated: true } : {}),
        ...(!private_ && now.clean ? { clean: true } : {}),
      };
    },
    /** Le frasi di una chiamata non portano le modalità: si offre solo se il backend ha già quelle mostrate. */
    canCall: !incognito && !unverified && SAVED_MODES.every((m) => !flags[m] || (threadId !== null && choice.saved[m] === true)),
    /** Prima di una chiamata le modalità mostrate si ripetono al backend: `false` se non le ha salvate. */
    confirmForCall: async (): Promise<boolean> => {
      if (!threadId) return true;
      const { isolated, clean } = choices.protectionOf(threadId);
      if (!isolated && !clean) return true;
      try {
        await setThreadModes(threadId, { ...(isolated ? { isolated } : {}), ...(clean ? { clean } : {}) });
      } catch (err) {
        notify('error', `Chiamata non avviata: le modalità della chat non sono salvate (${formatApiError(err)}).`);
        return false;
      }
      return current.current === threadId;
    },
  };
}
