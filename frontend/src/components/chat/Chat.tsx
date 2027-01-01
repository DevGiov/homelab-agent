import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Image as ImageIcon } from 'lucide-react';
import type { ResolveApprovalResponse } from '../../api/approvals';
import type { FormattedMessage } from '../../api/chat';
import type { TaskSummary } from '../../api/tasks';
import { warmModel, type ModelRef } from '../../api/providers';
import type { PromptEdit, SendOptions } from '../../hooks/useChat';
import type { QueuedMessage } from '../../hooks/useTurnQueue';
import { useChatOptions } from '../../hooks/useChatOptions';
import { useConversationChoices, type ConversationChoices } from '../../hooks/useConversationChoices';
import { useConversationModes } from '../../hooks/useConversationModes';
import { MemoryBanner } from './MemoryBanner';
import { GpuBanner } from './GpuBanner';
import { useImageAttachments } from '../../hooks/useImageAttachments';
import { useConfirm } from '../../hooks/useConfirm';
import { improveRequest } from '../../api/brief';
import { createNote, noteErrorMessage } from '../../api/notes';
import { useFeedback } from '../../hooks/useFeedback';
import { useCall } from '../../hooks/useCall';
import { useSpeech } from '../../hooks/useSpeech';
import { useVoiceStatus } from '../../hooks/useVoiceStatus';
import { useThreadContext } from '../../hooks/useThreadContext';
import { useModelCatalog } from '../../hooks/useModelCatalog';
import { CallBar } from './CallBar';
import { ChatComposer } from './ChatComposer';
import { ChatErrorBanner } from './ChatErrorBanner';
import { ChatHeader } from './ChatHeader';
import { ContextGauge } from './ContextGauge';
import { FeedbackToast } from '../FeedbackToast';
import { ProjectThreadLabel } from '../projects/ProjectThreadLabel';
import { TasksButton } from '../tasks/TasksButton';
import type { MessageActions } from './ChatMessage';
import { ChatOptionsBar } from './ChatOptionsBar';
import { ImageLightbox } from './ImageLightbox';
import { MessageList } from './MessageList';
import { ConfirmDialog } from '../ConfirmDialog';
import { SensitivityBar, SensitivityHeaderChip } from '../sensitivity/SensitivityBar';
import { useSensitivityBarVisibility } from '../sensitivity/useSensitivityBarVisibility';
import { useConversationLevel } from '../sensitivity/useConversationLevel';
import { chosenAnswers, chosenOptions, lastAssistant, redoWarning, type ProviderRedo } from '../../utils/chatMessages';
import { swapFor, swapRequest } from '../../utils/modelSwap';
import { usageBeforeCompaction, usageOf } from '../../utils/contextUsage';
import { runSlashCommand } from '../../utils/slashCommands';
import { joinTags, type SensitivityLevel } from '../../utils/sensitivity';
import { NOTES_ROUTE } from '../../utils/route';

interface ChatProps {
  currentThreadId: string | null;
  currentThreadTitle?: string | null;
  /** Livello minimo della conversazione salvato dal backend (null = pubblico) e chi lo aggiorna. */
  threadLevel?: SensitivityLevel | null;
  onThreadLevelSaved?: (level: SensitivityLevel) => void;
  /** La conversazione aperta è in incognito. */
  incognitoThread?: boolean;
  /** Modalità e livello di ogni conversazione, tenuti da App; senza, li tiene la chat finché resta montata. */
  choices?: ConversationChoices;
  /** Non si sa ancora se la conversazione aperta esiste: non ci si scrive. */
  unverified?: boolean;
  /** Isolata o Pulita cambiate sul backend. */
  onThreadModesSaved?: () => void;
  /** Il modello (con il suo provider) salvato nella conversazione; null se non ne ha uno. */
  threadModel?: ModelRef | null;
  messages: FormattedMessage[];
  /** I task della conversazione (l'ultima lettura della cronologia): i loro messaggi si mostrano come un blocco. */
  taskSummaries?: TaskSummary[];
  /** Messaggi mandati durante un turno e in attesa di partire. */
  queuedMessages?: QueuedMessage[];
  onRemoveQueued?: (queueId: string) => void;
  onSendMessage: (input: string, options: SendOptions) => Promise<void>;
  onRegenerate?: (assistantMsgId: string) => Promise<void> | void;
  onAnswerLocally?: (assistantMsgId: string, provider: string) => Promise<void> | void;
  onRedoWithProvider?: (assistantMsgId: string, redo: ProviderRedo) => Promise<void> | void;
  onEditPrompt?: (userMsgId: string, edit: PromptEdit) => Promise<void> | void;
  onSwitchVersion?: (messageId: string, targetIndex: number) => void;
  onStop?: () => void;
  onPause?: () => void;
  onResume?: () => void;
  onApprovalResolved?: (requestId: string, action: string, res?: ResolveApprovalResponse) => void;
  isPaused?: boolean;
  isLoading: boolean;
  error: string | null;
  onClearError: () => void;
  onOpenMobileSidebar?: () => void;
  onOpenMobileToolLog?: () => void;
  onInspectMessage?: (assistantMsgId: string) => void;
  /** Un task della conversazione è finito: se ne rilegge la cronologia. */
  onTaskFinished?: () => void;
  /** In una chiamata è partito il turno di una frase: la conversazione, nuova o già aperta, va mostrata. */
  onCallTurn?: (threadId: string, words: string) => void;
  /** Apre una conversazione nuova e vuota (`/new` e `/clear`), come il pulsante "Nuova conversazione". */
  onNewThread?: () => void;
  /** "Nuova chat dal riepilogo": la conversazione creata va aperta. */
  onOpenNewThread?: (threadId: string, title: string) => void;
}

export const Chat: React.FC<ChatProps> = ({
  currentThreadId,
  currentThreadTitle,
  threadLevel = null,
  onThreadLevelSaved,
  incognitoThread = false,
  choices,
  unverified = false,
  onThreadModesSaved,
  threadModel = null,
  messages,
  taskSummaries,
  queuedMessages = [],
  onRemoveQueued,
  onSendMessage,
  onRegenerate,
  onAnswerLocally,
  onRedoWithProvider,
  onEditPrompt,
  onSwitchVersion,
  onStop,
  onPause,
  onResume,
  onApprovalResolved,
  isPaused = false,
  isLoading,
  error,
  onClearError,
  onOpenMobileSidebar,
  onOpenMobileToolLog,
  onInspectMessage,
  onTaskFinished,
  onCallTurn,
  onOpenNewThread,
  onNewThread,
}) => {
  const models = useModelCatalog();
  const options = useChatOptions(currentThreadId, models.startModel, threadModel);
  const { confirm, dialog: swapDialog } = useConfirm();
  const attachments = useImageAttachments();
  const ownChoices = useConversationChoices(currentThreadId);
  const store = choices ?? ownChoices;
  const conversation = useConversationLevel(currentThreadId, threadLevel, onThreadLevelSaved, incognitoThread, store);
  // Il contesto (W23): il misuratore, il riepilogo, le note di ripiegamento e il comando /compact
  const { feedback, notify } = useFeedback();
  const voice = useVoiceStatus();
  const voiceError = useCallback((message: string) => notify('error', message), [notify]);
  const { speaking, speak, stop: stopSpeaking } = useSpeech(voiceError);
  // Cambiando conversazione la lettura di quella prima si ferma
  useEffect(() => stopSpeaking, [currentThreadId, stopSpeaking]);
  const { call, start: startCall, hangUp, toggleMute, leaveThread } = useCall({
    // La prima frase di una chiamata cominciata in una chat nuova le dà l'id, come un primo messaggio
    onTurn: (threadId, words) => {
      store.markSent();
      onCallTurn?.(threadId, words);
    },
    onError: voiceError,
  });
  const memory = useConversationModes(currentThreadId, {
    choices: store,
    incognitoThread,
    isLoading,
    inCall: call !== null,
    unverified,
    notify,
    onSaved: onThreadModesSaved,
  });
  const { incognito, isolated, clean } = memory.controls;
  useEffect(() => leaveThread(currentThreadId), [currentThreadId, leaveThread]);
  const threadContext = useThreadContext(currentThreadId, { isLoading, incognito, notify });
  const contextUsage = useMemo(() => usageOf(messages), [messages]);
  // Una compattazione a mano rende vecchi i numeri dell'ultimo turno: si ricorda quanti messaggi c'erano quando è comparsa
  const compactions = threadContext.context?.compactions;
  const latestCompaction = compactions?.[compactions.length - 1];
  const seenCompaction = useRef<{ thread: string | null; id: number | null }>({ thread: null, id: null });
  const [compactedAt, setCompactedAt] = useState<{ thread: string | null; count: number } | null>(null);
  const contextLoaded = threadContext.context !== null;
  useEffect(() => {
    // Finché il contesto della conversazione aperta non è arrivato, le sue note non sono "nuove": si aspetta
    if (!contextLoaded) return;
    const previous = seenCompaction.current;
    const id = latestCompaction?.id ?? null;
    seenCompaction.current = { thread: currentThreadId, id };
    if (latestCompaction?.trigger === 'manual' && previous.thread === currentThreadId && previous.id !== id) {
      setCompactedAt({ thread: currentThreadId, count: messages.length });
    }
    // Solo quando compare una nota nuova: il numero di messaggi è quello di quel momento
  }, [latestCompaction, currentThreadId, contextLoaded]); // eslint-disable-line react-hooks/exhaustive-deps
  const usageStale = usageBeforeCompaction(
    latestCompaction,
    messages[messages.length - 1]?.id,
    compactedAt && compactedAt.thread === currentThreadId ? compactedAt.count : null,
    messages.length,
  );
  const openNewChat = async () => {
    const created = await threadContext.newChat();
    if (created) onOpenNewThread?.(created.threadId, created.title);
  };
  /** `/note`: un appunto senza turno e senza messaggio. `false` = il testo resta nel campo. */
  const takeNote = async (text: string) => {
    if (!text) {
      notify('error', 'Scrivi il testo dopo il comando: /note comprare le viti.');
      return false;
    }
    try {
      const { created } = await createNote(text);
      // Da una chat che non lascia tracce l'appunto ne lascia una: lo si dice
      const outside = incognito || isolated;
      const saved = created
        ? outside ? 'Appunto salvato fuori da questa chat.' : 'Appunto salvato.'
        : outside ? "C'era già tra gli appunti, fuori da questa chat." : "C'era già tra gli appunti.";
      notify('success', saved, { label: 'Vedi gli appunti', route: NOTES_ROUTE });
      return true;
    } catch (err) {
      notify('error', noteErrorMessage(err, 'Appunto non salvato'));
      return false;
    }
  };
  const runCommand = (text: string) =>
    runSlashCommand(text, {
      compact: async () => {
        if (!currentThreadId) notify('error', 'Non c\'è ancora una conversazione da compattare.');
        else await threadContext.compact();
      },
      say: (help) => notify('success', help),
      note: takeNote,
      newChat: () => onNewThread?.(),
    });
  // Etichetta mostrata: il livello scelto, unito a quella dell'ultima risposta (motivi compresi)
  const levelTag = conversation.level === 'public'
    ? null
    : { label: conversation.level, untrusted: false, reasons: [`conversazione:${conversation.level}`] };
  const conversationTag = joinTags(levelTag, lastAssistant(messages)?.sensitivity);
  const sensitivityBar = useSensitivityBarVisibility(conversationTag);
  const [lightboxUrl, setLightboxUrl] = useState<string | null>(null);
  const bannerError = error || conversation.error || memory.notice;
  const clearBanner = () => {
    memory.clearNotice();
    onClearError();
  };
  const checking = unverified ? 'Sto controllando la conversazione...' : undefined;

  const changeLevel = (next: SensitivityLevel) => {
    if (next === conversation.level) return;
    // Le frasi di una chiamata portano il livello con cui è cominciata, e rimetterebbero quello
    if (call) notify('error', 'Il livello si cambia a chiamata finita.');
    else if (!unverified) conversation.requestChange(next);
  };

  const title = incognitoThread ? 'Conversazione in incognito' : currentThreadTitle || (currentThreadId ? `Conversazione ${currentThreadId}` : 'Nuova conversazione');
  const textOnlyModel = options.selection && !models.isVisionModel(options.selection) ? options.selection.model : null;

  /** `false` se l'invio non è partito («Annulla» sul cambio di modello): il campo tiene il testo. */
  const send = (text: string): boolean | Promise<boolean> => {
    const images = attachments.images.map((img) => img.dataUrl);
    const go = () => {
      store.markSent();
      onSendMessage(text, { ...options.toSendOptions(images.length > 0 ? images : undefined), ...memory.sendModes(), sensitivity: conversation.level });
      attachments.clear();
      return true;
    };
    // Il modello della conversazione non è quello in memoria: inviare lo scambia sulla GPU, quindi prima si chiede
    const swap = swapFor(models.providers, options.selection);
    if (!swap) return go();
    return confirm(swapRequest(swap)).then((ok) => (ok ? go() : false));
  };

  /** Un pulsante di un blocco: parte come un messaggio, con le scelte della chat; il testo lo prende il server. */
  const choose = (blockId: string, option: { id: string; label: string }) => {
    const go = () => {
      store.markSent();
      void onSendMessage(option.label, {
        ...options.toSendOptions(undefined),
        ...memory.sendModes(),
        sensitivity: conversation.level,
        uiChoice: { block_id: blockId, option_id: option.id },
      });
    };
    const swap = swapFor(models.providers, options.selection);
    if (!swap) go();
    else void confirm(swapRequest(swap)).then((ok) => ok && go());
  };

  const beginCall = async () => {
    const swap = swapFor(models.providers, options.selection);
    if (swap && !(await confirm(swapRequest(swap)))) return;
    if (!(await memory.confirmForCall())) return;
    stopSpeaking();
    const { provider, model, reasoningEffort } = options.toSendOptions(undefined);
    await startCall({ threadId: currentThreadId, provider, model, reasoningEffort, sensitivity: conversation.level });
  };

  /** «Migliora»: riscrive il testo con il modello della conversazione. Se quel modello ne scaricherebbe un altro, prima si chiede. */
  const improve = async (text: string) => {
    const swap = swapFor(models.providers, options.selection);
    if (swap && !(await confirm(swapRequest(swap)))) return null;
    try {
      return await improveRequest(text, {
        threadId: currentThreadId,
        provider: options.selection?.provider,
        model: options.selection?.model,
        incognito,
        clean: memory.sendModes().clean,
        sensitivity: conversation.level,
      });
    } catch (err) {
      notify('error', err instanceof Error ? err.message : 'Riscrittura non riuscita: il testo resta com\'era.');
      return null;
    }
  };

  const actions: MessageActions = {
    onExecutePlan: (summary) => onSendMessage(summary, { mode: 'act', execute: true, securityMode: options.securityMode }),
    onOpenImage: setLightboxUrl,
    // Con la coda non vuota la conversazione sta per cambiare: rigenerare o modificare qui la riscriverebbe
    onRegenerate: queuedMessages.length > 0 ? undefined : onRegenerate,
    onEditPrompt: queuedMessages.length > 0 ? undefined : onEditPrompt,
    onAnswerLocally: queuedMessages.length > 0 ? undefined : onAnswerLocally,
    onRedoWithProvider:
      queuedMessages.length > 0 || !onRedoWithProvider
        ? undefined
        : async (id, redo) => {
            if (await confirm({ title: `Rifare la risposta con ${redo.provider}?`, message: redoWarning(redo), confirmLabel: 'Rifai' })) void onRedoWithProvider(id, redo);
          },
    onSwitchVersion,
    onApprovalResolved,
    onInspect: onInspectMessage,
    onTaskFinished,
    onSpeak: voice?.speak && !call
      ? (msg) => (speaking?.id === msg.id ? stopSpeaking() : void speak(msg.id, msg.content, msg.sensitivity?.label))
      : undefined,
    speaking,
    onChoose: call || queuedMessages.length > 0 || unverified ? undefined : choose,
    chosenOptions: chosenOptions(messages),
    chosenAnswers: chosenAnswers(messages),
    incognito,
  };

  return (
    <div
      {...attachments.dropZoneProps}
      className="@container/chat flex-1 min-w-0 flex flex-col h-full bg-transparent text-fg overflow-hidden relative"
    >
      {attachments.isDragging && (
        <div className="absolute inset-0 z-40 bg-accent/20 border-2 border-dashed border-accent flex flex-col items-center justify-center pointer-events-none transition-all duration-150">
          <div className="p-5 rounded-2xl glass-card border border-accent/60 shadow-2xl flex items-center gap-3 bg-panel/95">
            <ImageIcon size={32} className="text-accent-text animate-bounce" />
            <div>
              <p className="text-sm font-semibold text-fg">Rilascia l'immagine qui</p>
              <p className="text-xs text-fg-muted">Verrà allegata alla richiesta multimodale</p>
            </div>
          </div>
        </div>
      )}

      <MemoryBanner modes={memory.controls} />
      <GpuBanner />

      <ChatHeader
        title={title}
        mode={options.mode}
        onModeChange={options.setMode}
        execute={options.execute}
        onExecuteChange={options.setExecute}
        onOpenMobileSidebar={onOpenMobileSidebar}
        onOpenMobileToolLog={onOpenMobileToolLog}
        actions={
          <TasksButton
            threadId={currentThreadId}
            refreshKey={messages.filter((m) => m.task).length}
            conversation={{
              blocked: checking ?? (incognito ? 'In incognito non si avviano lavori esterni: il lavoro e il suo risultato si salvano.' : undefined),
              isolated,
              clean,
            }}
          />
        }
        status={sensitivityBar.hidden ? <SensitivityHeaderChip tag={conversationTag} onShow={sensitivityBar.show} /> : null}
      />

      {!incognito && <ProjectThreadLabel threadId={currentThreadId} />}

      {!sensitivityBar.hidden && (
        <SensitivityBar tag={conversationTag} chosen={conversation.level} onHide={sensitivityBar.hide} />
      )}
      <ConfirmDialog request={conversation.confirmRequest} onAnswer={conversation.answer} />
      <ConfirmDialog {...swapDialog} />
      <ConfirmDialog {...memory.dialog} />

      {bannerError && <ChatErrorBanner message={bannerError} onClose={clearBanner} />}

      <MessageList
        messages={messages}
        taskSummaries={taskSummaries}
        threadId={currentThreadId}
        isLoading={isLoading}
        isPaused={isPaused}
        actions={actions}
        models={models}
        editDefaults={{ mode: options.mode, model: options.selection }}
        inCall={call !== null}
        queued={queuedMessages}
        onRemoveQueued={onRemoveQueued}
        compactions={threadContext.context?.compactions}
      />

      <div className="p-3 sm:p-4 border-t border-border glass-input-bar shrink-0 flex flex-col gap-2">
        <ChatOptionsBar
          options={options}
          models={models}
          memory={memory.controls}
          level={conversation.level}
          onLevelChange={changeLevel}
          contextGauge={
            <ContextGauge
              usage={contextUsage}
              modelWindow={models.contextWindowOf(options.selection ?? models.startModel)}
              threadId={currentThreadId}
              thread={threadContext}
              incognito={incognito}
              turnRunning={isLoading}
              onNewChat={openNewChat}
              confirm={confirm}
              stale={usageStale}
            />
          }
        />
        {call && <CallBar call={call} onToggleMute={toggleMute} onHangUp={hangUp} />}
        <ChatComposer
          attachments={attachments}
          isLoading={isLoading}
          isPaused={isPaused}
          textOnlyModel={textOnlyModel}
          blocked={checking}
          onSend={send}
          onStop={onStop}
          onPause={onPause}
          onResume={onResume}
          onOpenImage={setLightboxUrl}
          onCommand={runCommand}
          onImprove={improve}
          dictation={voice?.listen && !call ? { maxSeconds: voice.max_seconds, threadId: incognito ? null : currentThreadId, provider: options.selection?.provider, model: options.selection?.model, onError: voiceError, onStart: stopSpeaking } : undefined}
          onStart={() => void warmModel({ threadId: incognito ? null : currentThreadId, provider: options.selection?.provider, model: options.selection?.model })}
          // In incognito la conversazione non si salva: a una chiamata, che è fatta di turni salvati, non resta dove stare.
          // Isolata e Pulita che il backend non ha ancora non le porterebbe: viaggiano solo con un messaggio
          onCall={voice?.listen && voice.speak && !call && memory.canCall && onCallTurn ? () => void beginCall() : undefined}
        />
      </div>

      <FeedbackToast feedback={feedback} />

      {lightboxUrl && <ImageLightbox url={lightboxUrl} onClose={() => setLightboxUrl(null)} />}
    </div>
  );
};
