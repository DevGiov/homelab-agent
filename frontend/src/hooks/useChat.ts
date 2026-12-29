import { useState, useCallback, useRef, useEffect } from 'react';
import { newThreadId } from '../utils/ids';
import {
  sendStreamMessage,
  attachToThreadStream,
  stopChatStream,
  pauseChatStream,
  resumeChatStream,
  StreamError,
  type AgentMode,
  type ChatResponse,
  type ExecutionTraceItem,
  type FallbackReason,
  type FormattedMessage,
  type MessageVersion,
  type ReasoningEffort,
  type SecurityMode,
  type DelegationMode,
  type StreamHandlers,
  type WebSearchMode,
} from '../api/chat';
import { ApiError } from '../api/http';
import {
  deleteIncognito,
  getThreadDetails,
  removeQueuedMessage,
  saveMessageVersions,
  switchMessageVersion,
  type ThreadDetails,
} from '../api/threads';
import type { ResolveApprovalResponse } from '../api/approvals';
import type { TaskSummary } from '../api/tasks';
import { approvalRequest } from '../utils/approvalCard';
import { sendErrorMessage } from '../utils/error';
import {
  applySnapshot,
  diagnosticsOf,
  extractMessageVersion,
  finalizeMessage,
  incognitoFrom,
  incognitoKept,
  lastAssistant,
  markApprovalResolved,
  markResolvedApprovals,
  mirrorToVersion,
  nowTime,
  takeRequestPlace,
  webPrefetchFromEvent,
  withApproval,
  withFallback,
  withUiBlock,
  type ChatDiagnostics,
} from '../utils/chatMessages';
import type { ModelRef } from '../api/providers';
import type { UiChoiceRef } from '../api/ui';
import { isLevel, type SensitivityLevel } from '../utils/sensitivity';
import type { ConversationChoices } from './useConversationChoices';
import { toChatRequest, useTurnQueue } from './useTurnQueue';

// Dopo un `final` con `queued_next` il turno nuovo parte quasi subito: si riprova per circa 3 s finché il thread è attivo
const QUEUE_ATTACH_ATTEMPTS = 10;
const QUEUE_ATTACH_DELAY_MS = 300;
const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

/**
 * Tempi dello stream (modificabili dai test). Il backend manda un battito `: ping` dopo 15 s di silenzio: oltre `stallMs`
 * senza byte lo stream è considerato morto. Dopo una caduta ci si riaggancia subito e poi con un backoff fino a
 * `reconnectDelaysMs.at(-1)`; dopo `maxReconnects` cadute di fila si rinuncia.
 */
export const STREAM_TIMING = {
  stallMs: 45_000,
  watchdogTickMs: 5_000,
  reconnectDelaysMs: [0, 1_000, 2_000, 4_000, 8_000, 16_000, 30_000],
  maxReconnects: 12,
  // Un collegamento che ha retto così a lungo azzera il conteggio delle cadute
  healthyMs: 20_000,
};

/** Perché uno stream è stato interrotto da questo lato: `user` (Interrompi), `stall` (nessun byte), `replaced` (un altro stream per lo stesso thread). */
type AbortReason = 'user' | 'stall' | 'replaced';

/** Un turno seguito dalla UI: l'invio, la rigenerazione, un aggancio o la ripresa dopo un'approvazione. Uno per thread. */
interface Follow {
  controller: AbortController;
  lastActivity: number;
  gotEvent: boolean;
  /** `final` ricevuto, o thread non più attivo: il turno è chiuso. */
  finished: boolean;
  /** Il backend ha messo il messaggio in coda: lo stream si chiude da solo senza `final`. */
  queued: boolean;
  /** La richiesta è arrivata al backend: ha risposto, o il turno risulta in corso. */
  reached: boolean;
  abortedBy: AbortReason | null;
  /** In attesa del prossimo tentativo di riaggancio. */
  reconnecting: boolean;
  /** Sveglia l'attesa del backoff: ritenta subito. */
  wake: (() => void) | null;
  /** Il messaggio che questo turno sta riempiendo: porta l'avviso di riconnessione. */
  update: MessageUpdate | null;
  /** Aggiunge ai handler il conteggio dell'attività e degli eventi che servono al riaggancio. */
  track: (handlers: StreamHandlers) => StreamHandlers;
}

const wasStoppedHere = (f: Follow) => f.abortedBy === 'user' || f.abortedBy === 'replaced';

function newFollow(): Follow {
  const follow: Follow = {
    controller: new AbortController(),
    lastActivity: Date.now(),
    gotEvent: false,
    finished: false,
    queued: false,
    reached: false,
    abortedBy: null,
    reconnecting: false,
    wake: null,
    update: null,
    track: (h) => ({
      ...h,
      onOpen: () => {
        follow.reached = true;
        h.onOpen?.();
      },
      onActivity: () => {
        follow.lastActivity = Date.now();
        h.onActivity?.();
      },
      onEvent: (type) => {
        follow.gotEvent = true;
        h.onEvent?.(type);
      },
      onFinal: (response) => {
        follow.finished = true;
        h.onFinal?.(response);
      },
      onQueued: (event) => {
        follow.queued = true;
        h.onQueued?.(event);
      },
    }),
  };
  return follow;
}

/** Ferma lo stream di un turno da questo lato (il turno sul backend continua). */
function abortFollow(follow: Follow, reason: AbortReason) {
  follow.abortedBy ??= reason;
  follow.controller.abort();
  follow.wake?.();
}

/**
 * Un errore da cui si può riprendere: la rete, non il backend. Un `ApiError` o un evento `error` sono errori veri;
 * nei tentativi di riaggancio restano ritentabili il backend non raggiungibile (status 0) e gli errori 5xx.
 */
function isRecoverable(err: unknown, retryServerErrors: boolean): boolean {
  if (err instanceof StreamError) return false;
  if (err instanceof ApiError) return retryServerErrors && (err.status === 0 || err.status >= 500);
  return true;
}

type Outcome = 'done' | 'dropped' | 'stopped';

export interface SendOptions {
  mode?: AgentMode;
  execute: boolean;
  reasoningEffort?: ReasoningEffort;
  provider?: string;
  model?: string;
  incognito?: boolean;
  isolated?: boolean;
  clean?: boolean;
  /** Solo in incognito: quanti messaggi vengono prima (lo calcola `handleSendMessage`). */
  incognitoKeep?: number;
  webSearch?: WebSearchMode;
  images?: string[];
  securityMode?: SecurityMode;
  delegation?: DelegationMode;
  /** Livello minimo della conversazione (app/security/flows.py). */
  sensitivity?: SensitivityLevel;
  /** Il messaggio è un pulsante di un blocco di `show_ui`; il testo è l'etichetta, da mostrare. */
  uiChoice?: UiChoiceRef;
}

export interface PromptEdit {
  content: string;
  mode?: AgentMode;
  provider?: string;
  model?: string;
  reasoningEffort?: ReasoningEffort;
}

const NO_DIAGNOSTICS: ChatDiagnostics = {};

/** L'insieme con o senza `id`; lo stesso oggetto se non cambia nulla. */
function withMember(set: ReadonlySet<string>, id: string, present: boolean): ReadonlySet<string> {
  if (set.has(id) === present) return set;
  const next = new Set(set);
  if (present) next.add(id);
  else next.delete(id);
  return next;
}

type MessageUpdate = (fn: (msg: FormattedMessage) => FormattedMessage) => void;

/** La risoluzione di un'approvazione; `response` e la trace ci sono se il backend ha già eseguito il tool e risposto. */
export type ApprovalResolution = ResolveApprovalResponse & {
  response?: string;
  execution_trace?: ExecutionTraceItem[];
  arguments?: Record<string, any>;
  incognito_lost?: boolean;
};

export function useChat(
  currentThreadId: string | null,
  onThreadCreated?: (id: string, firstMessage: string, incognito?: boolean) => void,
  /** Un turno è finito (`final`): chi ha l'elenco delle conversazioni lo rilegge. */
  onTurnFinished?: (threadId: string) => void,
  /** Una conversazione in incognito è stata lasciata e cancellata. */
  onIncognitoDiscarded?: (threadId: string) => void,
  /** Ciò che la pagina mostra di ogni conversazione: ogni invio lo porta. */
  choices?: ConversationChoices
) {
  const [threadMessagesMap, setThreadMessagesMap] = useState<Record<string, FormattedMessage[]>>({});
  // I task di ogni conversazione, come li ha dati l'ultima lettura della cronologia: la chat ne raggruppa i messaggi (W18)
  const [threadTasksMap, setThreadTasksMap] = useState<Record<string, TaskSummary[]>>({});
  const messagesRef = useRef(threadMessagesMap);
  messagesRef.current = threadMessagesMap;
  // Cosa ha detto la lettura della cronologia: `empty` non è una conversazione salvata
  const [savedHistory, setSavedHistory] = useState<Record<string, 'saved' | 'empty'>>({});
  const [currentThreadTitle, setCurrentThreadTitle] = useState<string | null>(null);
  // Più conversazioni possono lavorare insieme: ciò che la pagina dice di un turno è per conversazione
  const [streaming, setStreaming] = useState<ReadonlySet<string>>(new Set());
  const [loading, setLoading] = useState<ReadonlySet<string>>(new Set());
  const [paused, setPausedThreads] = useState<ReadonlySet<string>>(new Set());
  const [errors, setErrors] = useState<Record<string, string | null>>({});
  const [diagnosticsMap, setDiagnosticsMap] = useState<Record<string, ChatDiagnostics>>({});
  const setPaused = useCallback((threadId: string, on: boolean) => setPausedThreads((prev) => withMember(prev, threadId, on)), []);
  const setThreadError = useCallback((threadId: string, message: string | null) => {
    setErrors((prev) => ((prev[threadId] ?? null) === message ? prev : { ...prev, [threadId]: message }));
  }, []);
  const diagnose = useCallback((threadId: string, next: ChatDiagnostics | ((d: ChatDiagnostics) => ChatDiagnostics)) => {
    setDiagnosticsMap((prev) => ({ ...prev, [threadId]: typeof next === 'function' ? next(prev[threadId] ?? {}) : next }));
  }, []);
  // Livello minimo della conversazione aperta, come salvato dal backend
  const [threadLevel, setThreadLevel] = useState<SensitivityLevel | null>(null);
  // Modello (con il suo provider) salvato nella conversazione aperta; null se non ne ha uno
  const [threadModel, setThreadModel] = useState<ModelRef | null>(null);
  // Cambiando conversazione titolo, livello e modello sono quelli del thread nuovo, che arrivano con il suo storico
  useEffect(() => {
    setCurrentThreadTitle(null);
    setThreadLevel(null);
    setThreadModel(null);
  }, [currentThreadId]);

  // I callback di un turno vivono più a lungo del render che li ha creati: leggono la conversazione aperta e il callback
  // di fine turno da qui
  const currentThreadIdRef = useRef<string | null>(currentThreadId);
  currentThreadIdRef.current = currentThreadId;
  const onTurnFinishedRef = useRef(onTurnFinished);
  onTurnFinishedRef.current = onTurnFinished;

  // Le conversazioni in incognito di questa pagina: il backend non le salva, quindi il loro storico è solo qui
  const [incognitoThreads, setIncognitoThreads] = useState<ReadonlySet<string>>(new Set());
  const incognitoRef = useRef(incognitoThreads);
  const setIncognitoThread = useCallback((threadId: string, incognito: boolean) => {
    if (incognitoRef.current.has(threadId) === incognito) return;
    const next = new Set(incognitoRef.current);
    if (incognito) next.add(threadId);
    else next.delete(threadId);
    incognitoRef.current = next;
    setIncognitoThreads(next);
  }, []);

  // Un turno seguito per thread, ciascuno col suo AbortController: "Interrompi" ferma quello che l'utente vede
  const streamsRef = useRef<Map<string, Follow>>(new Map());
  const {
    queued: queuedMessages,
    setQueue,
    addQueued,
    submit: submitQueued,
    remove: handleRemoveQueued,
    queuedOf,
  } = useTurnQueue(currentThreadId, setThreadError);
  // Le conversazioni dopo il cui turno ne parte uno dalla coda (da `final.queued_next`, da uno stop con la coda non vuota, o da un invio accodato)
  const followQueueRef = useRef<Set<string>>(new Set());
  const loadHistoryRef = useRef<(threadId: string, waitActive?: boolean) => Promise<void>>(async () => {});
  const followQueue = useCallback(async (threadId: string) => {
    if (followQueueRef.current.delete(threadId)) await loadHistoryRef.current(threadId, true);
  }, []);
  const noteQueuedNext = useCallback((threadId: string, response: ChatResponse) => {
    if (response.queued_next) followQueueRef.current.add(threadId);
  }, []);

  const clearChatError = useCallback(() => {
    if (currentThreadIdRef.current) setThreadError(currentThreadIdRef.current, null);
  }, [setThreadError]);

  const updateThread = useCallback((threadId: string, fn: (msgs: FormattedMessage[]) => FormattedMessage[]) => {
    setThreadMessagesMap((prev) => ({ ...prev, [threadId]: fn(prev[threadId] || []) }));
  }, []);

  const messageUpdater = useCallback(
    (threadId: string, msgId: string): MessageUpdate =>
      (fn) => updateThread(threadId, (msgs) => msgs.map((m) => (m.id === msgId ? fn(m) : m))),
    [updateThread]
  );

  /** Handler comuni per i delta in streaming del messaggio dell'assistente aggiornato da `update`. */
  const liveHandlers = useCallback(
    (threadId: string, update: MessageUpdate, query: string): StreamHandlers => ({
      onReasoning: (delta) => update((m) => ({ ...m, reasoning_content: (m.reasoning_content || '') + delta })),
      // Il testo che arriva è la risposta, o la prossima nota: la nota vecchia non sta più sotto l'indicatore
      onContent: (delta) => update((m) => ({ ...m, content: (m.content || '') + delta, liveNote: undefined })),
      // Il testo già trasmesso è stato scartato (nuovo tentativo, pseudo-chiamata di tool): riparte da zero, il ragionamento resta
      onContentReset: () => update((m) => ({ ...m, content: '' })),
      onMode: (mode) => {
        update((m) => ({ ...m, mode }));
        diagnose(threadId, (d) => ({ ...d, activeMode: mode }));
      },
      // La nota di avanzamento del passo: la riga sotto l'indicatore di attesa finché il modello non ne scrive un'altra
      onProgress: (progress) => update((m) => ({ ...m, liveNote: progress.text })),
      onStep: (step) => update((m) => ({ ...m, liveStep: step.phase === 'start' ? { tool: step.tool, summary: step.summary } : undefined })),
      onPlan: (plan) => {
        update((m) => ({ ...m, ...plan }));
        diagnose(threadId, (d) => ({ ...d, activePlan: plan.plan_steps, activePlanStructure: plan.plan_structure }));
      },
      onApproval: (approval) => update((m) => withApproval(m, approval)),
      onUiBlock: (block) => update((m) => withUiBlock(m, block)),
      // Pausa e ripresa decise da un altro dispositivo
      onStatus: (status) => {
        if (status === 'paused') setPaused(threadId, true);
        else if (status === 'running') setPaused(threadId, false);
      },
      onMetrics: (metrics) => update((m) => ({ ...m, metrics })),
      onFallback: (note) => update((m) => withFallback(m, note)),
      onSync: (snapshot) => {
        update((m) => applySnapshot(m, snapshot));
        if (snapshot.mode) diagnose(threadId, (d) => ({ ...d, activeMode: snapshot.mode }));
        if (snapshot.is_paused !== undefined) setPaused(threadId, Boolean(snapshot.is_paused));
      },
      onRetrieval: (event, data) =>
        diagnose(threadId, (d) => ({ ...d, activeWebPrefetch: webPrefetchFromEvent(d.activeWebPrefetch, event, data, query) })),
    }),
    [diagnose, setPaused]
  );

  /** Il `final` di un turno: coda, titolo, diagnostica, elenco delle conversazioni. */
  const finishTurn = useCallback(
    (threadId: string, response: ChatResponse) => {
      noteQueuedNext(threadId, response);
      if (response.thread_title && threadId === currentThreadIdRef.current) setCurrentThreadTitle(response.thread_title);
      diagnose(threadId, diagnosticsOf(response));
      onTurnFinishedRef.current?.(threadId);
    },
    [noteQueuedNext, diagnose]
  );

  /**
   * Handler di un turno che riempie il messaggio `update` e lo chiude con il `final`. `resumedRequestId`: il turno riprende
   * dopo quella richiesta, e il `final` può dire che la risposta ne prende il posto.
   */
  const turnHandlers = useCallback(
    (threadId: string, update: MessageUpdate, query: string, resumedRequestId?: string): StreamHandlers => ({
      ...liveHandlers(threadId, update, query),
      onFinal: (response) => {
        finishTurn(threadId, response);
        update((m) => finalizeMessage(response, m.id, m.reasoning_content));
        if (response.replaces_message_id) updateThread(threadId, (msgs) => takeRequestPlace(msgs, resumedRequestId));
      },
    }),
    [liveHandlers, finishTurn, updateThread]
  );

  const endFollow = useCallback((threadId: string, follow: Follow) => {
    const streams = streamsRef.current;
    // Un altro stream ha preso il posto di questo per lo stesso thread: non lo si chiude
    if (streams.get(threadId) !== follow) return;
    streams.delete(threadId);
    setStreaming((prev) => withMember(prev, threadId, false));
    setPaused(threadId, false);
  }, [setPaused]);

  /** La cronologia di una conversazione è arrivata (o non arriverà). */
  const settleLoading = useCallback((threadId: string) => setLoading((prev) => withMember(prev, threadId, false)), []);

  /** Mette lo storico salvato del thread nello stato; restituisce i messaggi. */
  const applyHistory = useCallback(
    (threadId: string, details: ThreadDetails): FormattedMessage[] => {
      const messages = markResolvedApprovals(details.messages ?? []);
      if (threadId === currentThreadIdRef.current) {
        setCurrentThreadTitle(details.title || null);
        setThreadLevel(isLevel(details.sensitivity_level) ? details.sensitivity_level : null);
        setThreadModel(details.provider && details.model ? { provider: details.provider, model: details.model } : null);
      }
      const level = details.sensitivity_level;
      if (isLevel(level)) choices?.update(threadId, (c) => (c.level === level ? c : { ...c, level }));
      updateThread(threadId, () => messages);
      setThreadTasksMap((prev) => ({ ...prev, [threadId]: details.tasks ?? [] }));
      setQueue(threadId, details.queued);
      diagnose(threadId, diagnosticsOf(lastAssistant(messages)));
      return messages;
    },
    [updateThread, setQueue, choices, diagnose]
  );

  /** Il messaggio che l'aggancio a un turno in corso riempie: l'ultimo dell'assistente, o uno nuovo. */
  const liveMessageFor = useCallback(
    (threadId: string, details: ThreadDetails, messages: FormattedMessage[]): MessageUpdate => {
      setPaused(threadId, Boolean(details.is_paused));
      // Il seguito di un turno sospeso su un'approvazione è un messaggio nuovo, non quello con la richiesta: ne prende il
      // posto al `final`. Se l'ultimo messaggio è dell'utente (un messaggio della coda appena partito) il turno è nuovo
      const last = messages[messages.length - 1];
      const reuse = last?.sender === 'assistant' && !approvalRequest(last);
      const assistantMsgId = reuse ? last.id : `ast_live_${threadId}`;
      if (!reuse) {
        diagnose(threadId, {});
        updateThread(threadId, (msgs) => [
          ...msgs,
          { id: assistantMsgId, sender: 'assistant', content: '', reasoning_content: '', timestamp: nowTime() },
        ]);
      }
      return messageUpdater(threadId, assistantMsgId);
    },
    [updateThread, messageUpdater, setPaused, diagnose]
  );

  /**
   * Il riaggancio: rilegge il thread (lo storico è la verità) e, se il turno lavora ancora, si riattacca al suo stream, il cui
   * snapshot `sync` porta tutto quello che è stato prodotto nel frattempo.
   */
  const resync = useCallback(
    async (threadId: string, follow: Follow, signal: AbortSignal) => {
      const details = await getThreadDetails(threadId);
      if (signal.aborted || wasStoppedHere(follow)) return;
      // In incognito non c'è uno storico da rileggere: si riprende il messaggio che si stava riempiendo
      const local = incognitoRef.current.has(threadId) ? follow.update : null;
      const messages = local ? [] : applyHistory(threadId, details);
      if (details.is_active) follow.reached = true;
      if (!details.is_active) {
        // In incognito non c'è uno storico che dica se il messaggio è arrivato: senza risposta del backend, è un errore
        if (local && !follow.reached) throw new StreamError('La connessione è caduta e non si sa se il messaggio è arrivato. Riprova.');
        local?.((m) => ({ ...m, reconnecting: false }));
        follow.finished = true;
        return;
      }
      const update = local ?? liveMessageFor(threadId, details, messages);
      follow.update = update;
      await attachToThreadStream(threadId, follow.track(turnHandlers(threadId, update, '')), signal);
    },
    [applyHistory, liveMessageFor, turnHandlers]
  );

  /** Un tentativo di stream, col controllo dei byte: dice come è finito. Rilancia gli errori veri. */
  const runAttempt = useCallback(
    async (follow: Follow, attempt: (signal: AbortSignal) => Promise<void>, retryServerErrors: boolean): Promise<Outcome> => {
      if (wasStoppedHere(follow)) return 'stopped';
      follow.controller = new AbortController();
      follow.abortedBy = null;
      follow.lastActivity = Date.now();
      follow.gotEvent = false;
      follow.finished = false;
      follow.queued = false;
      const timer = setInterval(() => {
        if (!follow.abortedBy && Date.now() - follow.lastActivity >= STREAM_TIMING.stallMs) abortFollow(follow, 'stall');
      }, STREAM_TIMING.watchdogTickMs);
      try {
        await attempt(follow.controller.signal);
      } catch (err) {
        if (!isRecoverable(err, retryServerErrors)) throw err;
        console.warn('Stream interrotto, ci si riaggancia:', err);
      } finally {
        clearInterval(timer);
      }
      if (follow.finished || follow.queued) return 'done';
      if (wasStoppedHere(follow)) return 'stopped';
      return 'dropped';
    },
    []
  );

  /**
   * Segue un turno fino alla fine. Un errore di rete o uno stream che finisce senza `final` non chiudono il turno: il messaggio
   * resta con l'avviso "Riconnessione…" e ci si riaggancia al thread, subito e poi con un backoff. Un errore del backend
   * (`ApiError`, evento `error`) viene rilanciato. `first` apre il primo stream; i successivi sono sempre agganci al thread.
   */
  const followTurn = useCallback(
    async (threadId: string, first: (signal: AbortSignal, follow: Follow) => Promise<void>): Promise<void> => {
      const previous = streamsRef.current.get(threadId);
      if (previous) abortFollow(previous, 'replaced');
      const follow = newFollow();
      streamsRef.current.set(threadId, follow);
      setStreaming((prev) => withMember(prev, threadId, true));
      try {
        let retrying = false;
        let failures = 0;
        for (;;) {
          const startedAt = Date.now();
          const outcome = await runAttempt(
            follow,
            retrying ? (signal) => resync(threadId, follow, signal) : (signal) => first(signal, follow),
            retrying
          );
          if (outcome !== 'dropped') return;

          const healthy = follow.gotEvent && Date.now() - startedAt >= STREAM_TIMING.healthyMs;
          failures = healthy ? 1 : failures + 1;
          if (failures > STREAM_TIMING.maxReconnects) {
            follow.update?.((m) => ({ ...m, reconnecting: false }));
            setThreadError(threadId, 'Connessione persa. Il turno continua sul server: ricarica la pagina per rivederlo.');
            return;
          }
          follow.reconnecting = true;
          follow.update?.((m) => ({ ...m, reconnecting: true }));
          const delays = STREAM_TIMING.reconnectDelaysMs;
          const delay = delays[Math.min(failures - 1, delays.length - 1)];
          await new Promise<void>((resolve) => {
            const timer = setTimeout(resolve, delay);
            follow.wake = () => {
              clearTimeout(timer);
              resolve();
            };
          });
          follow.wake = null;
          follow.reconnecting = false;
          retrying = true;
        }
      } catch (err) {
        // Il backend fa partire il messaggio in coda anche dopo un turno finito male. In incognito non c'è uno storico
        // dove ritrovarlo: si segue da qui, come dopo un turno andato bene
        if (incognitoRef.current.has(threadId) && queuedOf(threadId).length > 0) followQueueRef.current.add(threadId);
        throw err;
      } finally {
        endFollow(threadId, follow);
      }
    },
    [runAttempt, resync, endFollow, queuedOf, setThreadError]
  );

  // La pagina torna visibile (o riemerge dalla cache indietro/avanti): uno stream caduto mentre era in background si riprende
  // subito; uno che non riceve byte da troppo tempo si interrompe e ci si riaggancia. Lo stesso al ritorno della rete.
  useEffect(() => {
    const recover = (force: boolean) => {
      for (const follow of streamsRef.current.values()) {
        if (follow.reconnecting) follow.wake?.();
        else if (!follow.abortedBy && (force || Date.now() - follow.lastActivity >= STREAM_TIMING.stallMs)) abortFollow(follow, 'stall');
      }
    };
    const onVisibility = () => {
      if (document.visibilityState === 'visible') recover(false);
    };
    const onPageShow = (e: PageTransitionEvent) => {
      if (e.persisted) recover(true);
    };
    const onOnline = () => recover(false);
    document.addEventListener('visibilitychange', onVisibility);
    window.addEventListener('pageshow', onPageShow);
    window.addEventListener('online', onOnline);
    return () => {
      document.removeEventListener('visibilitychange', onVisibility);
      window.removeEventListener('pageshow', onPageShow);
      window.removeEventListener('online', onOnline);
    };
  }, []);

  /**
   * Il turno dopo di una conversazione in incognito (dalla coda, o partito subito): lo storico del backend non c'è, quindi la
   * domanda è quella che la pagina ha in mano (`started`, o il messaggio uscito dalla coda).
   */
  const startedRef = useRef<Map<string, { input: string; images?: string[]; keep?: number }>>(new Map());
  const followIncognito = useCallback(
    async (threadId: string) => {
      const started = startedRef.current.get(threadId);
      startedRef.current.delete(threadId);
      let details;
      try {
        details = await getThreadDetails(threadId);
        for (let i = 1; !details.is_active && i < QUEUE_ATTACH_ATTEMPTS; i++) {
          await sleep(QUEUE_ATTACH_DELAY_MS);
          details = await getThreadDetails(threadId);
        }
      } catch (err) {
        console.warn(`Turno in incognito ${threadId} non ripreso:`, err);
        settleLoading(threadId);
        return;
      }
      if (!details.is_active || !incognitoRef.current.has(threadId)) {
        settleLoading(threadId);
        return;
      }
      const waiting = new Set((details.queued ?? []).map((q) => q.queue_id));
      const before = queuedOf(threadId);
      const left = before.find((q) => !waiting.has(q.queue_id));
      const next = started ?? (left && { input: left.task, images: left.previews, keep: left.keep });
      // Partito contando anche risposte che poi non sono arrivate (un errore, un messaggio tolto dalla coda): il backend ne
      // ha di meno senza aver perso nulla, e il suo `incognito_lost` non vale
      const overcounted = (next?.keep ?? 0) > incognitoKept(messagesRef.current[threadId] ?? []);
      setQueue(threadId, before.filter((q) => waiting.has(q.queue_id)));
      const stamp = Date.now();
      const assistantMsgId = `ast_${stamp}`;
      const timestamp = nowTime();
      updateThread(threadId, (msgs) => [
        ...msgs,
        ...(next ? [{ id: `user_${stamp}`, sender: 'user' as const, content: next.input, images: next.images, timestamp, incognito: true }] : []),
        { id: assistantMsgId, sender: 'assistant', content: '', reasoning_content: '', timestamp },
      ]);
      const update = messageUpdater(threadId, assistantMsgId);
      void followTurn(threadId, (signal, follow) => {
        follow.update = update;
        const handlers = turnHandlers(threadId, update, next?.input ?? '');
        const onFinal = overcounted ? (response: ChatResponse) => handlers.onFinal?.({ ...response, incognito_lost: false }) : handlers.onFinal;
        return attachToThreadStream(threadId, follow.track({ ...handlers, onFinal }), signal);
      })
        .catch((err) => {
          console.error('Errore nello stream riagganciato:', err);
          // Non c'è uno storico da rileggere: l'errore si mette qui, e la risposta mancata non si conta
          const errMsg = sendErrorMessage(err, 'Errore durante la generazione');
          setThreadError(threadId, `Errore dell'API: ${errMsg}`);
          update((m) => ({ ...m, content: `Errore: ${errMsg}`, isError: true }));
        })
        .finally(() => void followQueue(threadId));
    },
    [settleLoading, queuedOf, setQueue, updateThread, messageUpdater, followTurn, turnHandlers, followQueue, setThreadError]
  );

  const loadThreadHistory = useCallback(
    async (threadId: string, waitActive = false) => {
      if (streamsRef.current.has(threadId)) return;
      if (incognitoRef.current.has(threadId)) {
        if (waitActive) await followIncognito(threadId);
        return;
      }
      setLoading((prev) => withMember(prev, threadId, true));
      let details;
      try {
        details = await getThreadDetails(threadId);
        for (let i = 1; waitActive && !details.is_active && i < QUEUE_ATTACH_ATTEMPTS; i++) {
          await sleep(QUEUE_ATTACH_DELAY_MS);
          details = await getThreadDetails(threadId);
        }
      } catch (err) {
        console.warn(`Storico del thread ${threadId} non caricato:`, err);
        settleLoading(threadId);
        return;
      }

      const history = details.messages?.length ? 'saved' : 'empty';
      setSavedHistory((prev) => (prev[threadId] === history ? prev : { ...prev, [threadId]: history }));
      const messages = applyHistory(threadId, details);
      if (!details.is_active) {
        settleLoading(threadId);
        return;
      }

      // Turno ancora in esecuzione in background: ci si riaggancia allo stream live (senza aspettarne la fine)
      const live = details;
      settleLoading(threadId); // da qui lo dice lo stream
      void followTurn(threadId, (signal, follow) => {
        const update = liveMessageFor(threadId, live, messages);
        follow.update = update;
        return attachToThreadStream(threadId, follow.track(turnHandlers(threadId, update, '')), signal);
      })
        .catch((err) => console.error('Errore nello stream riagganciato:', err))
        .finally(() => void followQueue(threadId));
    },
    [applyHistory, liveMessageFor, turnHandlers, followTurn, settleLoading, followQueue, followIncognito]
  );
  loadHistoryRef.current = loadThreadHistory;

  // Una volta per ogni conversazione aperta, anche mentre un'altra è in streaming. Non ricarica quella dello stream in
  // corso (la conversazione nuova del primo messaggio, o una a cui si torna): il controllo è in loadThreadHistory.
  useEffect(() => {
    if (currentThreadId) loadThreadHistory(currentThreadId);
  }, [currentThreadId, loadThreadHistory]);

  /** Lascia una conversazione in incognito: il turno si ferma, e sulla pagina e sul backend non ne resta nulla. */
  const discardIncognito = useCallback(
    async (threadId: string) => {
      const follow = streamsRef.current.get(threadId);
      const waiting = queuedOf(threadId);
      if (follow) {
        abortFollow(follow, 'user');
        endFollow(threadId, follow);
      }
      setIncognitoThread(threadId, false);
      setThreadMessagesMap((prev) => Object.fromEntries(Object.entries(prev).filter(([id]) => id !== threadId)));
      setQueue(threadId, []);
      onIncognitoDiscarded?.(threadId);
      // Senza aspettare: prima la coda, o lo stop la farebbe partire; poi il turno, e infine la memoria
      await Promise.allSettled(waiting.map((q) => removeQueuedMessage(threadId, q.queue_id)));
      if (follow) await stopChatStream(threadId).catch((err) => console.warn('Stop non riuscito:', err));
      await deleteIncognito(threadId).catch((err) => console.warn('Conversazione in incognito non cancellata:', err));
    },
    [queuedOf, endFollow, setIncognitoThread, setQueue, onIncognitoDiscarded]
  );

  const openedThread = useRef(currentThreadId);
  useEffect(() => {
    const left = openedThread.current;
    openedThread.current = currentThreadId;
    if (left && left !== currentThreadId && incognitoRef.current.has(left)) void discardIncognito(left);
  }, [currentThreadId, discardIncognito]);

  const handleSendMessage = useCallback(
    async (input: string, chosen: SendOptions) => {
      const threadId = currentThreadId || newThreadId();
      setThreadError(threadId, null);
      // Ciò che la pagina mostra parte con il messaggio, anche da chi non lo dice (piano, modifica di un invio fallito)
      const { sensitivity, ...modes } = choices?.protectionOf(currentThreadId) ?? {};
      const asked: SendOptions = sensitivity && !chosen.sensitivity ? { ...chosen, sensitivity } : chosen;
      // Una conversazione in incognito lo resta, qualunque cosa dica chi invia; le altre due modalità lì non servono
      const options: SendOptions = chosen.incognito || incognitoRef.current.has(threadId)
        ? {
            ...asked,
            incognito: true,
            isolated: undefined,
            clean: undefined,
            // I messaggi in coda partono prima di questo, ognuno con la sua risposta
            incognitoKeep: incognitoKept(messagesRef.current[threadId] ?? []) + 2 * queuedOf(threadId).length,
          }
        : { ...asked, ...modes };
      if (options.incognito) setIncognitoThread(threadId, true);

      // Turno in corso: il messaggio va in coda e compare a parte; parte quando finisce il turno attuale
      if (streamsRef.current.has(threadId)) {
        // Una scelta non si accoda: quando partirebbe, la conversazione sarebbe già andata avanti
        if (options.uiChoice) return;
        if (!(await submitQueued(threadId, input, options))) {
          // Il turno è partito subito: lo si segue appena finisce quello in corso (se è già finito, subito)
          // In incognito non c'è uno storico da cui rileggere la domanda: la si tiene da parte per l'aggancio
          if (options.incognito) startedRef.current.set(threadId, { input, images: options.images, keep: options.incognitoKeep });
          if (streamsRef.current.has(threadId)) followQueueRef.current.add(threadId);
          else await loadThreadHistory(threadId, true);
        }
        return;
      }

      if (!currentThreadId) onThreadCreated?.(threadId, input, options.incognito);

      const images = options.images?.length ? options.images : undefined;
      const timestamp = nowTime();
      const userMsgId = `user_${Date.now()}`;
      const assistantMsgId = `ast_${Date.now()}`;
      updateThread(threadId, (msgs) => [
        ...msgs,
        {
          id: userMsgId, sender: 'user', content: input, images, timestamp, security_mode: options.securityMode, incognito: options.incognito, webSearch: options.webSearch,
          ...(options.uiChoice ? { chosen: true, ui_choice: options.uiChoice } : {}),
        },
        { id: assistantMsgId, sender: 'assistant', content: '', reasoning_content: '', timestamp },
      ]);

      const request = toChatRequest(threadId, input, options, images);
      const update = messageUpdater(threadId, assistantMsgId);
      diagnose(threadId, {});
      let sentBy: Follow | undefined;
      const markUnsent = () => {
        if (sentBy?.reached) return;
        updateThread(threadId, (msgs) => msgs.map((m) => (m.id === userMsgId || m.id === assistantMsgId ? { ...m, unsent: true } : m)));
      };
      try {
        await followTurn(threadId, (signal, follow) => {
          sentBy = follow;
          follow.update = update;
          return sendStreamMessage(
            request,
            follow.track({
              ...turnHandlers(threadId, update, input),
              onEvent: (type) => {
                if (type !== 'queued') choices?.delivered(threadId, options);
              },
              // Il thread aveva già un turno (fermato da poco, o di un altro dispositivo): il messaggio è in coda, non in conversazione
              onQueued: (event) => {
                updateThread(threadId, (msgs) => msgs.filter((m) => m.id !== userMsgId && m.id !== assistantMsgId));
                addQueued(threadId, event, input, images, options.incognitoKeep);
                followQueueRef.current.add(threadId);
              },
            }),
            signal
          );
        });
        markUnsent();
      } catch (err) {
        console.error('Invio del messaggio fallito:', err);
        markUnsent();
        const errMsg = sendErrorMessage(err, "Invio del messaggio all'agente non riuscito");
        setThreadError(threadId, `Errore dell'API: ${errMsg}`);
        // Una scelta rifiutata non è successa: via il messaggio, e il pulsante resta com'era
        if (options.uiChoice && !sentBy?.reached) {
          updateThread(threadId, (msgs) => msgs.filter((m) => m.id !== userMsgId && m.id !== assistantMsgId));
          await followQueue(threadId);
          return;
        }
        updateThread(threadId, (msgs) => [
          ...msgs.filter((m) => m.id !== assistantMsgId),
          { id: `err_${Date.now()}`, sender: 'assistant', content: `Errore: ${errMsg}`, timestamp: nowTime(), isError: true },
        ]);
      }
      await followQueue(threadId);
    },
    [currentThreadId, onThreadCreated, updateThread, messageUpdater, turnHandlers, followTurn, addQueued, submitQueued, loadThreadHistory, followQueue, setIncognitoThread, choices, queuedOf, setThreadError, diagnose]
  );

  /** Stop, pausa e ripresa vanno al turno della conversazione che l'utente vede, mai a quello di un'altra. */
  const withOpenThread = useCallback(async (action: (threadId: string) => Promise<unknown>, label: string): Promise<string | null> => {
    const threadId = currentThreadIdRef.current;
    if (!threadId) return null;
    try {
      await action(threadId);
      return threadId;
    } catch (err) {
      console.warn(`${label} non riuscito:`, err);
      return null;
    }
  }, []);

  const handleStop = useCallback(async () => {
    const threadId = currentThreadIdRef.current;
    if (!threadId) return;
    const follow = streamsRef.current.get(threadId);
    if (follow) abortFollow(follow, 'user');
    await withOpenThread(stopChatStream, 'Stop');
    if (follow) endFollow(threadId, follow);
    // Lo stop ferma solo il turno in corso: la coda parte
    if (queuedOf(threadId).length > 0) {
      followQueueRef.current.add(threadId);
      await followQueue(threadId);
    }
  }, [withOpenThread, endFollow, queuedOf, followQueue]);

  const handlePause = useCallback(async () => {
    const threadId = await withOpenThread(pauseChatStream, 'Pausa');
    if (threadId) setPaused(threadId, true);
  }, [withOpenThread, setPaused]);

  const handleResume = useCallback(async () => {
    const threadId = await withOpenThread(resumeChatStream, 'Ripresa');
    if (threadId) setPaused(threadId, false);
  }, [withOpenThread, setPaused]);

  const handleSwitchVersion = useCallback(
    (messageId: string, targetIndex: number) => {
      if (!currentThreadId) return;
      const msgs = threadMessagesMap[currentThreadId] || [];
      const updated = msgs.map((m) => {
        const target = m.versions?.[targetIndex];
        return m.id === messageId && target ? { ...m, ...target, versionIndex: targetIndex, versions: m.versions } : m;
      });
      updateThread(currentThreadId, () => updated);
      const last = lastAssistant(updated);
      if (last?.id === messageId) diagnose(currentThreadId, diagnosticsOf(last));
      if (!incognitoRef.current.has(currentThreadId)) switchMessageVersion(currentThreadId, messageId, targetIndex);
    },
    [currentThreadId, threadMessagesMap, updateThread, diagnose]
  );

  const isLoadingChat = currentThreadId !== null && (streaming.has(currentThreadId) || loading.has(currentThreadId));

  /** Rigenera la risposta; `editedPrompt` è il prompt appena modificato, non ancora visibile nello stato. */
  const handleRegenerateMessage = useCallback(
    async (assistantMsgId: string, editedPrompt?: FormattedMessage, override?: { provider: string; model?: string; grant?: FallbackReason[] }) => {
      if (!currentThreadId || isLoadingChat || queuedMessages.length > 0) return;
      const threadId = currentThreadId;
      const msgs = threadMessagesMap[threadId] || [];
      const astIndex = msgs.findIndex((m) => m.id === assistantMsgId);
      if (astIndex === -1) return;
      const astMsg = msgs[astIndex];
      const userMsg = editedPrompt ?? msgs.slice(0, astIndex).reverse().find((m) => m.sender === 'user');
      // Il testo di un pulsante non si rimanda come messaggio scritto
      if (!userMsg || userMsg.chosen) return;

      // La rigenerazione diventa una nuova versione nel carosello del messaggio
      const versions: MessageVersion[] = [
        ...(astMsg.versions?.length ? astMsg.versions : [extractMessageVersion(astMsg)]),
        { id: `ast_regen_${Date.now()}`, content: '', reasoning_content: '', timestamp: nowTime(), mode: astMsg.mode },
      ];
      const versionIndex = versions.length - 1;
      const update = messageUpdater(threadId, assistantMsgId);
      const incognito = userMsg.incognito || incognitoRef.current.has(threadId) || undefined;
      const { sensitivity, ...modes } = choices?.protectionOf(threadId) ?? {};
      // In incognito il backend ricorda solo ciò che gli si dice di tenere: i messaggi prima della domanda che si rifà.
      // Quelli dopo li dimentica, e spariscono anche di qui
      let keep: number | undefined;
      // Rifare un messaggio che sta sopra quelli persi: la riga si sposta qui
      let forgotten = false;
      if (incognito) {
        const userIndex = msgs.slice(0, astIndex).map((m) => m.sender).lastIndexOf('user');
        keep = incognitoKept(msgs, userIndex);
        forgotten = userIndex > 0 && userIndex <= incognitoFrom(msgs);
        updateThread(threadId, (all) => all.slice(0, astIndex + 1));
      }
      update((m) => ({
        ...m,
        content: '',
        reasoning_content: '',
        execution_trace: undefined,
        ui_blocks: undefined,
        plan_steps: undefined,
        plan_structure: undefined,
        metrics: undefined,
        fallbacks: undefined,
        memory_withheld: undefined,
        approval_required: undefined,
        request_id: undefined,
        approval_state: undefined,
        approval_resolved: undefined,
        approval_action: undefined,
        question: undefined,
        isError: false,
        versionIndex,
        versions,
      }));
      const updateWithVersion: MessageUpdate = (fn) => update((m) => mirrorToVersion(fn(m), versionIndex));
      const live = liveHandlers(threadId, updateWithVersion, userMsg.content);
      let streamedReasoning = '';

      diagnose(threadId, {});
      let sentBy: Follow | undefined;
      try {
        await followTurn(threadId, (signal, follow) => {
          sentBy = follow;
          follow.update = updateWithVersion;
          return sendStreamMessage(
            {
              input: userMsg.content,
              thread_id: threadId,
              force_mode: (userMsg.mode as AgentMode) || undefined,
              execute: true,
              reasoning_effort: userMsg.reasoningEffort,
              // "Rispondi in locale" (SENSITIVITY_DESIGN 9.7): il provider di ripiego con il suo modello predefinito.
              // "Rifai con ..." (9.10): il provider scelto con il suo modello, e il consenso per questa risposta
              provider: override ? override.provider : userMsg.provider,
              model: override ? override.model : userMsg.model,
              provider_grant: override?.grant,
              // Un turno in incognito si rifà in incognito: senza, la domanda e la risposta finirebbero nella cronologia
              incognito,
              incognito_keep: keep,
              ...(incognito ? {} : modes),
              sensitivity,
              web_search: userMsg.webSearch,
              images: userMsg.images,
              security_mode: userMsg.security_mode,
            },
            follow.track({
              ...live,
              onEvent: (type) => {
                if (type !== 'queued' && !incognito) choices?.delivered(threadId, modes);
              },
              onReasoning: (delta) => {
                streamedReasoning += delta;
                live.onReasoning?.(delta);
              },
              onFinal: (response) => {
                finishTurn(threadId, response);
                const final = finalizeMessage(response, assistantMsgId, streamedReasoning);
                const finalVersions = versions.map((v, idx) => (idx === versionIndex ? extractMessageVersion(final) : v));
                update((m) => ({ ...m, ...final, ...(forgotten ? { incognito_lost: true } : {}), versions: finalVersions, versionIndex }));
                if (!incognito) saveMessageVersions(threadId, assistantMsgId, finalVersions, versionIndex);
              },
              // Il thread aveva già un turno: la richiesta è in coda, e lo storico riletto a suo tempo rimette la risposta com'era
              onQueued: (event) => {
                addQueued(threadId, event, userMsg.content, userMsg.images);
                followQueueRef.current.add(threadId);
              },
            }),
            signal
          );
        });
      } catch (err) {
        console.error('Rigenerazione fallita:', err);
        const errMsg = sendErrorMessage(err, 'Errore durante la rigenerazione');
        setThreadError(threadId, errMsg);
        update((m) => ({ ...m, content: `[Errore: ${errMsg}]`, isError: true }));
      }
      // La domanda che non era mai arrivata, se ora è arrivata si conta
      if (userMsg.unsent && sentBy?.reached) messageUpdater(threadId, userMsg.id)((m) => ({ ...m, unsent: undefined }));
      await followQueue(threadId);
    },
    [currentThreadId, isLoadingChat, queuedMessages.length, threadMessagesMap, updateThread, messageUpdater, liveHandlers, finishTurn, followTurn, addQueued, followQueue, choices, setThreadError, diagnose]
  );

  const handleEditPrompt = useCallback(
    async (userMsgId: string, edit: PromptEdit) => {
      if (!currentThreadId || isLoadingChat || queuedMessages.length > 0) return;
      const msgs = threadMessagesMap[currentThreadId] || [];
      const userIndex = msgs.findIndex((m) => m.id === userMsgId);
      if (userIndex === -1) return;
      const userMsg = msgs[userIndex];
      if (userMsg.chosen) return;

      // Il prompt modificato diventa una nuova versione del messaggio utente
      const timestamp = nowTime();
      const { content, mode, provider, model, reasoningEffort } = edit;
      const versions: MessageVersion[] = [
        ...(userMsg.versions?.length ? userMsg.versions : [extractMessageVersion(userMsg)]),
        { id: `user_edit_${Date.now()}`, content, timestamp, mode, provider, model, reasoningEffort, images: userMsg.images },
      ];
      const versionIndex = versions.length - 1;
      const editedMsg: FormattedMessage = { ...userMsg, content, mode, provider, model, reasoningEffort, timestamp, versions, versionIndex };
      messageUpdater(currentThreadId, userMsgId)(() => editedMsg);
      if (!userMsg.incognito) saveMessageVersions(currentThreadId, userMsgId, versions, versionIndex);

      const nextMsg = msgs[userIndex + 1];
      if (nextMsg?.sender === 'assistant') {
        await handleRegenerateMessage(nextMsg.id, editedMsg);
      } else {
        await handleSendMessage(content, {
          mode,
          execute: true,
          reasoningEffort,
          provider,
          model,
          webSearch: userMsg.webSearch,
          images: userMsg.images,
          securityMode: userMsg.security_mode,
        });
      }
    },
    [currentThreadId, isLoadingChat, queuedMessages.length, threadMessagesMap, messageUpdater, handleRegenerateMessage, handleSendMessage]
  );

  /** Una richiesta di approvazione è stata decisa: dalla scheda nel messaggio o dal pannello laterale. */
  const handleApprovalResolved = useCallback(
    async (requestId: string, action: string, res?: ApprovalResolution) => {
      const threadId = res?.thread_id || currentThreadId;
      if (!threadId) return;

      // La scheda nel messaggio risulta decisa, qualunque sia l'origine della decisione
      updateThread(threadId, (msgs) => markApprovalResolved(msgs, requestId, action));

      // Il turno riprende dopo la decisione: il seguito arriva in streaming in un messaggio nuovo
      if (res?.resumed) {
        const assistantMsgId = `ast_res_${Date.now()}`;
        updateThread(threadId, (msgs) => [
          ...msgs,
          { id: assistantMsgId, sender: 'assistant', content: '', reasoning_content: '', timestamp: nowTime() },
        ]);
        const update = messageUpdater(threadId, assistantMsgId);
        diagnose(threadId, {});
        try {
          await followTurn(threadId, (signal, follow) => {
            follow.update = update;
            return attachToThreadStream(threadId, follow.track(turnHandlers(threadId, update, '', requestId)), signal);
          });
        } catch (err) {
          console.error('Errore nello stream della ripresa:', err);
          // Fa fede lo stato salvato
          await loadThreadHistory(threadId);
        }
        await followQueue(threadId);
        return;
      }

      // Aggiornamento ottimistico se la risoluzione restituisce già la risposta del tool
      if (res?.response) {
        const answer = res.response;
        const executionTrace = res.execution_trace || [
          {
            step_id: 1,
            tool_name: res.tool_name || 'tool',
            args: res.arguments,
            result: res.result,
            reasoning: `Tool approvato ed eseguito (${action})`,
          },
        ];
        updateThread(threadId, (msgs) => [
          ...msgs,
          {
            id: `ast_res_${Date.now()}`,
            sender: 'assistant',
            content: answer,
            timestamp: nowTime(),
            mode: 'act',
            tool_used: res.tool_name,
            execution_trace: executionTrace,
            ...(res.incognito_lost ? { incognito_lost: true } : {}),
          },
        ]);
        diagnose(threadId, (d) => ({
          ...d,
          activeTool: res.tool_name || d.activeTool,
          activeExecutionTrace: res.execution_trace || d.activeExecutionTrace,
        }));
      }

      // Sincronizzazione completa con lo stato salvato dal backend
      await loadThreadHistory(threadId);
    },
    [currentThreadId, updateThread, messageUpdater, turnHandlers, followTurn, loadThreadHistory, followQueue, diagnose]
  );

  const currentMessages = currentThreadId ? threadMessagesMap[currentThreadId] || [] : [];
  const currentTasks = currentThreadId ? threadTasksMap[currentThreadId] : undefined;

  return {
    isIncognitoThread: currentThreadId !== null && incognitoThreads.has(currentThreadId),
    currentMessages,
    currentTasks,
    savedHistory,
    queuedMessages,
    handleRemoveQueued,
    currentThreadTitle,
    threadLevel,
    setThreadLevel,
    threadModel,
    isLoadingChat,
    isPaused: currentThreadId !== null && paused.has(currentThreadId),
    chatError: currentThreadId ? errors[currentThreadId] ?? null : null,
    clearChatError,
    handleSendMessage,
    handleRegenerateMessage,
    handleEditPrompt,
    handleSwitchVersion,
    handleStop,
    handlePause,
    handleResume,
    loadThreadHistory,
    handleApprovalResolved,
    diagnostics: (currentThreadId && diagnosticsMap[currentThreadId]) || NO_DIAGNOSTICS,
  };
}
