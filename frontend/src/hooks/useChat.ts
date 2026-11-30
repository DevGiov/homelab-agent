import { useState, useCallback, useRef, useEffect } from 'react';
import {
  sendStreamMessage,
  attachToThreadStream,
  stopChatStream,
  pauseChatStream,
  resumeChatStream,
  type AgentMode,
  type ChatResponse,
  type FormattedMessage,
  type MessageVersion,
  type SecurityMode,
  type StreamHandlers,
  type WebSearchMode,
} from '../api/chat';
import { getThreadDetails, saveMessageVersions, switchMessageVersion } from '../api/threads';
import { formatApiError } from '../utils/error';
import {
  applySnapshot,
  diagnosticsOf,
  extractMessageVersion,
  finalizeMessage,
  lastAssistant,
  markResolvedApprovals,
  mirrorToVersion,
  nowTime,
  webPrefetchFromEvent,
  withFallback,
  type ChatDiagnostics,
} from '../utils/chatMessages';
import type { ModelRef } from '../api/providers';
import { isLevel, type SensitivityLevel } from '../utils/sensitivity';
import { toChatRequest, useTurnQueue } from './useTurnQueue';

// Dopo un `final` con `queued_next` il turno nuovo parte quasi subito: si riprova per circa 3 s finché il thread è attivo
const QUEUE_ATTACH_ATTEMPTS = 10;
const QUEUE_ATTACH_DELAY_MS = 300;
const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

export interface SendOptions {
  mode?: AgentMode;
  execute: boolean;
  reasoningBudget?: number;
  provider?: string;
  model?: string;
  incognito?: boolean;
  webSearch?: WebSearchMode;
  images?: string[];
  securityMode?: SecurityMode;
  /** Livello minimo della conversazione (app/security/flows.py). */
  sensitivity?: SensitivityLevel;
}

export interface PromptEdit {
  content: string;
  mode?: AgentMode;
  provider?: string;
  model?: string;
  reasoningBudget?: number;
}

type MessageUpdate = (fn: (msg: FormattedMessage) => FormattedMessage) => void;

export function useChat(currentThreadId: string | null, onThreadCreated?: (id: string) => void) {
  const [threadMessagesMap, setThreadMessagesMap] = useState<Record<string, FormattedMessage[]>>({});
  const [currentThreadTitle, setCurrentThreadTitle] = useState<string | null>(null);
  const [isLoadingChat, setIsLoadingChat] = useState<boolean>(false);
  const [isPaused, setIsPaused] = useState<boolean>(false);
  const [chatError, setChatError] = useState<string | null>(null);
  const [diagnostics, setDiagnostics] = useState<ChatDiagnostics>({});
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

  const isSendingRef = useRef<boolean>(false);
  const abortControllerRef = useRef<AbortController | null>(null);
  const activeThreadIdRef = useRef<string | null>(null);
  // Thread a cui appartiene lo stream in corso (stato, per la UI)
  const [streamThreadId, setStreamThreadId] = useState<string | null>(null);
  const { queued: queuedMessages, setQueue, submit: submitQueued, remove: handleRemoveQueued } = useTurnQueue(currentThreadId, setChatError);
  // Thread dopo il cui turno ne parte uno dalla coda (da `final.queued_next`, o da uno stop con la coda non vuota)
  const followQueueRef = useRef<string | null>(null);
  const loadHistoryRef = useRef<(threadId: string, waitActive?: boolean) => Promise<void>>(async () => {});
  const followQueue = useCallback(async () => {
    const threadId = followQueueRef.current;
    followQueueRef.current = null;
    if (threadId) await loadHistoryRef.current(threadId, true);
  }, []);
  const noteQueuedNext = useCallback((threadId: string, response: ChatResponse) => {
    if (response.queued_next) followQueueRef.current = threadId;
  }, []);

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
    (update: MessageUpdate, query: string): StreamHandlers => ({
      onReasoning: (delta) => update((m) => ({ ...m, reasoning_content: (m.reasoning_content || '') + delta })),
      onContent: (delta) => update((m) => ({ ...m, content: (m.content || '') + delta })),
      onMetrics: (metrics) => update((m) => ({ ...m, metrics })),
      onFallback: (note) => update((m) => withFallback(m, note)),
      onSync: (snapshot) => {
        update((m) => applySnapshot(m, snapshot));
        if (snapshot.is_paused !== undefined) setIsPaused(Boolean(snapshot.is_paused));
      },
      onRetrieval: (event, data) =>
        setDiagnostics((d) => ({ ...d, activeWebPrefetch: webPrefetchFromEvent(d.activeWebPrefetch, event, data, query) })),
    }),
    []
  );

  const startStream = useCallback((threadId: string) => {
    const controller = new AbortController();
    abortControllerRef.current = controller;
    isSendingRef.current = true;
    activeThreadIdRef.current = threadId;
    setStreamThreadId(threadId);
    setIsLoadingChat(true);
    return controller.signal;
  }, []);

  const endStream = useCallback(() => {
    setIsLoadingChat(false);
    setIsPaused(false);
    isSendingRef.current = false;
    setStreamThreadId(null);
    abortControllerRef.current = null;
  }, []);

  const loadThreadHistory = useCallback(
    async (threadId: string, waitActive = false) => {
      if (isSendingRef.current && activeThreadIdRef.current === threadId) return;
      setIsLoadingChat(true);
      let details;
      try {
        details = await getThreadDetails(threadId);
        for (let i = 1; waitActive && !details.is_active && i < QUEUE_ATTACH_ATTEMPTS; i++) {
          await sleep(QUEUE_ATTACH_DELAY_MS);
          details = await getThreadDetails(threadId);
        }
      } catch (err) {
        console.warn(`Storico del thread ${threadId} non caricato:`, err);
        setIsLoadingChat(false);
        return;
      }

      const messages = markResolvedApprovals(details.messages ?? []);
      setCurrentThreadTitle(details.title || null);
      setThreadLevel(isLevel(details.sensitivity_level) ? details.sensitivity_level : null);
      setThreadModel(details.provider && details.model ? { provider: details.provider, model: details.model } : null);
      updateThread(threadId, () => messages);
      setQueue(threadId, details.queued);
      setDiagnostics(diagnosticsOf(lastAssistant(messages)));

      if (!details.is_active) {
        setIsLoadingChat(false);
        return;
      }

      // Turno ancora in esecuzione in background: ci si riaggancia allo stream live
      activeThreadIdRef.current = threadId;
      setIsPaused(Boolean(details.is_paused));
      // Il seguito di un turno sospeso su un'approvazione è un messaggio nuovo, non quello con la richiesta
      // Se l'ultimo messaggio è dell'utente (un messaggio della coda appena partito) il turno è nuovo
      const last = messages[messages.length - 1];
      const reuse = last?.sender === 'assistant' && !last.approval_required;
      const assistantMsgId = reuse ? last.id : `ast_live_${threadId}`;
      if (!reuse) {
        updateThread(threadId, (msgs) => [
          ...msgs,
          { id: assistantMsgId, sender: 'assistant', content: '', reasoning_content: '', timestamp: nowTime() },
        ]);
      }
      const update = messageUpdater(threadId, assistantMsgId);
      const signal = startStream(threadId);
      attachToThreadStream(
        threadId,
        {
          ...liveHandlers(update, ''),
          onFinal: (response) => {
            noteQueuedNext(threadId, response);
            update((m) => finalizeMessage(response, m.id, m.reasoning_content));
            setDiagnostics(diagnosticsOf(response));
          },
        },
        signal
      )
        .catch((err) => console.error('Errore nello stream riagganciato:', err))
        .finally(() => {
          endStream();
          void followQueue();
        });
    },
    [updateThread, messageUpdater, liveHandlers, startStream, endStream, setQueue, noteQueuedNext, followQueue]
  );
  loadHistoryRef.current = loadThreadHistory;

  // Una volta per ogni conversazione aperta, anche mentre un'altra è in streaming. Non ricarica quella dello stream in
  // corso (la conversazione nuova del primo messaggio, o una a cui si torna): il controllo è in loadThreadHistory.
  useEffect(() => {
    if (currentThreadId) loadThreadHistory(currentThreadId);
  }, [currentThreadId, loadThreadHistory]);

  const handleSendMessage = useCallback(
    async (input: string, options: SendOptions) => {
      setChatError(null);
      setIsPaused(false);

      const threadId = currentThreadId || `thread_${Date.now()}`;

      // Turno in corso: il messaggio va in coda e compare a parte; parte quando finisce il turno attuale
      if (isSendingRef.current) {
        // Un altro thread sta lavorando: qui non si parte (la UI blocca il campo, `isBusyElsewhere`)
        if (activeThreadIdRef.current !== threadId) return;
        if (!(await submitQueued(threadId, input, options))) await loadThreadHistory(threadId, true);
        return;
      }

      activeThreadIdRef.current = threadId;
      if (!currentThreadId) onThreadCreated?.(threadId);

      const images = options.images?.length ? options.images : undefined;
      const timestamp = nowTime();
      const assistantMsgId = `ast_${Date.now()}`;
      updateThread(threadId, (msgs) => [
        ...msgs,
        { id: `user_${Date.now()}`, sender: 'user', content: input, images, timestamp, security_mode: options.securityMode },
        { id: assistantMsgId, sender: 'assistant', content: '', reasoning_content: '', timestamp },
      ]);

      const request = toChatRequest(threadId, input, options, images);
      const update = messageUpdater(threadId, assistantMsgId);
      const signal = startStream(threadId);
      try {
        await sendStreamMessage(
          request,
          {
            ...liveHandlers(update, input),
            onFinal: (response) => {
              noteQueuedNext(threadId, response);
              update((m) => finalizeMessage(response, m.id, m.reasoning_content));
              setDiagnostics(diagnosticsOf(response));
            },
          },
          signal
        );
      } catch (err) {
        console.error('Invio del messaggio fallito:', err);
        const errMsg = formatApiError(err, "Invio del messaggio all'agente non riuscito");
        setChatError(`Errore dell'API: ${errMsg}`);
        updateThread(threadId, (msgs) => [
          ...msgs.filter((m) => m.id !== assistantMsgId),
          { id: `err_${Date.now()}`, sender: 'assistant', content: `Errore: ${errMsg}`, timestamp: nowTime(), isError: true },
        ]);
      } finally {
        endStream();
      }
      await followQueue();
    },
    [currentThreadId, onThreadCreated, updateThread, messageUpdater, liveHandlers, startStream, endStream, submitQueued, loadThreadHistory, noteQueuedNext, followQueue]
  );

  const withActiveThread = useCallback(
    async (action: (threadId: string) => Promise<unknown>, label: string) => {
      const threadId = activeThreadIdRef.current || currentThreadId;
      if (!threadId) return false;
      try {
        await action(threadId);
        return true;
      } catch (err) {
        console.warn(`${label} non riuscito:`, err);
        return false;
      }
    },
    [currentThreadId]
  );

  const handleStop = useCallback(async () => {
    abortControllerRef.current?.abort();
    await withActiveThread(stopChatStream, 'Stop');
    endStream();
    // Lo stop ferma solo il turno in corso: la coda parte
    const threadId = activeThreadIdRef.current || currentThreadId;
    if (threadId && queuedMessages.length > 0) {
      followQueueRef.current = threadId;
      await followQueue();
    }
  }, [withActiveThread, endStream, currentThreadId, queuedMessages.length, followQueue]);

  const handlePause = useCallback(async () => {
    if (await withActiveThread(pauseChatStream, 'Pausa')) setIsPaused(true);
  }, [withActiveThread]);

  const handleResume = useCallback(async () => {
    if (await withActiveThread(resumeChatStream, 'Ripresa')) setIsPaused(false);
  }, [withActiveThread]);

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
      if (last?.id === messageId) setDiagnostics(diagnosticsOf(last));
      switchMessageVersion(currentThreadId, messageId, targetIndex);
    },
    [currentThreadId, threadMessagesMap, updateThread]
  );

  /** Rigenera la risposta; `editedPrompt` è il prompt appena modificato, non ancora visibile nello stato. */
  const handleRegenerateMessage = useCallback(
    async (assistantMsgId: string, editedPrompt?: FormattedMessage, override?: { provider: string }) => {
      if (!currentThreadId || isLoadingChat || queuedMessages.length > 0) return;
      const threadId = currentThreadId;
      const msgs = threadMessagesMap[threadId] || [];
      const astIndex = msgs.findIndex((m) => m.id === assistantMsgId);
      if (astIndex === -1) return;
      const astMsg = msgs[astIndex];
      const userMsg = editedPrompt ?? msgs.slice(0, astIndex).reverse().find((m) => m.sender === 'user');
      if (!userMsg) return;

      // La rigenerazione diventa una nuova versione nel carosello del messaggio
      const versions: MessageVersion[] = [
        ...(astMsg.versions?.length ? astMsg.versions : [extractMessageVersion(astMsg)]),
        { id: `ast_regen_${Date.now()}`, content: '', reasoning_content: '', timestamp: nowTime(), mode: astMsg.mode },
      ];
      const versionIndex = versions.length - 1;
      const update = messageUpdater(threadId, assistantMsgId);
      update((m) => ({
        ...m,
        content: '',
        reasoning_content: '',
        execution_trace: undefined,
        plan_steps: undefined,
        plan_structure: undefined,
        metrics: undefined,
        fallbacks: undefined,
        memory_withheld: undefined,
        isError: false,
        versionIndex,
        versions,
      }));
      const updateWithVersion: MessageUpdate = (fn) => update((m) => mirrorToVersion(fn(m), versionIndex));
      const live = liveHandlers(updateWithVersion, userMsg.content);
      let streamedReasoning = '';

      const signal = startStream(threadId);
      try {
        await sendStreamMessage(
          {
            input: userMsg.content,
            thread_id: threadId,
            force_mode: (userMsg.mode as AgentMode) || undefined,
            execute: true,
            reasoning_budget: userMsg.reasoningBudget,
            // "Rispondi in locale" (SENSITIVITY_DESIGN 9.7): il provider di ripiego con il suo modello predefinito
            provider: override ? override.provider : userMsg.provider,
            model: override ? undefined : userMsg.model,
            images: userMsg.images,
            security_mode: userMsg.security_mode,
          },
          {
            ...live,
            onReasoning: (delta) => {
              streamedReasoning += delta;
              live.onReasoning?.(delta);
            },
            onFinal: (response) => {
              noteQueuedNext(threadId, response);
              if (response.thread_title) setCurrentThreadTitle(response.thread_title);
              const final = finalizeMessage(response, assistantMsgId, streamedReasoning);
              const finalVersions = versions.map((v, idx) => (idx === versionIndex ? extractMessageVersion(final) : v));
              update((m) => ({ ...m, ...final, versions: finalVersions, versionIndex }));
              saveMessageVersions(threadId, assistantMsgId, finalVersions, versionIndex);
              setDiagnostics(diagnosticsOf(response));
            },
          },
          signal
        );
      } catch (err) {
        console.error('Rigenerazione fallita:', err);
        const errMsg = formatApiError(err, 'Errore durante la rigenerazione');
        setChatError(errMsg);
        update((m) => ({ ...m, content: `[Errore: ${errMsg}]`, isError: true }));
      } finally {
        endStream();
      }
      await followQueue();
    },
    [currentThreadId, isLoadingChat, queuedMessages.length, threadMessagesMap, messageUpdater, liveHandlers, startStream, endStream, noteQueuedNext, followQueue]
  );

  const handleEditPrompt = useCallback(
    async (userMsgId: string, edit: PromptEdit) => {
      if (!currentThreadId || isLoadingChat || queuedMessages.length > 0) return;
      const msgs = threadMessagesMap[currentThreadId] || [];
      const userIndex = msgs.findIndex((m) => m.id === userMsgId);
      if (userIndex === -1) return;
      const userMsg = msgs[userIndex];

      // Il prompt modificato diventa una nuova versione del messaggio utente
      const timestamp = nowTime();
      const { content, mode, provider, model, reasoningBudget } = edit;
      const versions: MessageVersion[] = [
        ...(userMsg.versions?.length ? userMsg.versions : [extractMessageVersion(userMsg)]),
        { id: `user_edit_${Date.now()}`, content, timestamp, mode, provider, model, reasoningBudget, images: userMsg.images },
      ];
      const versionIndex = versions.length - 1;
      const editedMsg: FormattedMessage = { ...userMsg, content, mode, provider, model, reasoningBudget, timestamp, versions, versionIndex };
      messageUpdater(currentThreadId, userMsgId)(() => editedMsg);
      saveMessageVersions(currentThreadId, userMsgId, versions, versionIndex);

      const nextMsg = msgs[userIndex + 1];
      if (nextMsg?.sender === 'assistant') {
        await handleRegenerateMessage(nextMsg.id, editedMsg);
      } else {
        await handleSendMessage(content, {
          mode,
          execute: true,
          reasoningBudget,
          provider,
          model,
          images: userMsg.images,
          securityMode: userMsg.security_mode,
        });
      }
    },
    [currentThreadId, isLoadingChat, queuedMessages.length, threadMessagesMap, messageUpdater, handleRegenerateMessage, handleSendMessage]
  );

  const handleApprovalResolved = useCallback(
    async (action: string, res?: any) => {
      if (!currentThreadId) return;

      // Il turno riprende dopo la decisione: il seguito arriva in streaming in un messaggio nuovo
      if (res?.resumed) {
        const threadId = res.thread_id || currentThreadId;
        activeThreadIdRef.current = threadId;
        const assistantMsgId = `ast_res_${Date.now()}`;
        updateThread(threadId, (msgs) => [
          ...msgs,
          { id: assistantMsgId, sender: 'assistant', content: '', reasoning_content: '', timestamp: nowTime() },
        ]);
        const update = messageUpdater(threadId, assistantMsgId);
        const signal = startStream(threadId);
        let finished = false;
        try {
          await attachToThreadStream(
            threadId,
            {
              ...liveHandlers(update, ''),
              onFinal: (response) => {
                finished = true;
                noteQueuedNext(threadId, response);
                update((m) => finalizeMessage(response, m.id, m.reasoning_content));
                setDiagnostics(diagnosticsOf(response));
              },
            },
            signal
          );
        } catch (err) {
          console.error('Errore nello stream della ripresa:', err);
        } finally {
          endStream();
        }
        // Turno finito prima dell'aggancio, o stream interrotto: fa fede lo stato salvato
        if (!finished) await loadThreadHistory(threadId);
        await followQueue();
        return;
      }

      // Aggiornamento ottimistico se la risoluzione restituisce già la risposta del tool
      if (res?.response) {
        const executionTrace = res.execution_trace || [
          {
            step_id: 1,
            tool_name: res.tool_name || 'tool',
            args: res.arguments,
            result: res.result,
            reasoning: `Tool approvato ed eseguito (${action})`,
          },
        ];
        updateThread(currentThreadId, (msgs) => [
          ...msgs,
          {
            id: `ast_res_${Date.now()}`,
            sender: 'assistant',
            content: res.response,
            timestamp: nowTime(),
            mode: 'act',
            tool_used: res.tool_name,
            execution_trace: executionTrace,
          },
        ]);
        setDiagnostics((d) => ({
          ...d,
          activeTool: res.tool_name || d.activeTool,
          activeExecutionTrace: res.execution_trace || d.activeExecutionTrace,
        }));
      }

      // Sincronizzazione completa con lo stato salvato dal backend
      await loadThreadHistory(currentThreadId);
    },
    [currentThreadId, updateThread, messageUpdater, liveHandlers, startStream, endStream, loadThreadHistory, noteQueuedNext, followQueue]
  );

  const currentMessages = currentThreadId ? threadMessagesMap[currentThreadId] || [] : [];

  return {
    currentMessages,
    queuedMessages,
    handleRemoveQueued,
    /** Un turno di un'altra conversazione è in corso: qui non si può scrivere finché non finisce. */
    isBusyElsewhere: streamThreadId !== null && streamThreadId !== currentThreadId,
    currentThreadTitle,
    threadLevel,
    setThreadLevel,
    threadModel,
    isLoadingChat,
    isPaused,
    chatError,
    setChatError,
    handleSendMessage,
    handleRegenerateMessage,
    handleEditPrompt,
    handleSwitchVersion,
    handleStop,
    handlePause,
    handleResume,
    loadThreadHistory,
    handleApprovalResolved,
    diagnostics,
  };
}
