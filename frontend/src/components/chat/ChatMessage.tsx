import React, { useState } from 'react';
import { Bot, Check, Copy, Maximize2, Pencil, User } from 'lucide-react';
import type { ResolveApprovalResponse } from '../../api/approvals';
import type { AgentMode, FormattedMessage } from '../../api/chat';
import type { ModelRef } from '../../api/providers';
import type { PromptEdit } from '../../hooks/useChat';
import { useCopyFeedback } from '../../hooks/useCopyFeedback';
import type { ModelCatalog } from '../../hooks/useModelCatalog';
import type { Speaking } from '../../hooks/useSpeech';
import { MessageArtifacts } from '../automations/artifacts/ArtifactCard';
import { MarkdownRenderer } from '../MarkdownRenderer';
import { MessageUiBlocks } from '../ui-blocks/MessageUiBlocks';
import ReasoningBlock from '../ReasoningBlock';
import { STATUS_FILL } from '../../theme/statusFill';
import { approvalRequest } from '../../utils/approvalCard';
import { hasText, providerRedo, waitLabel, type ProviderRedo } from '../../utils/chatMessages';
import { ApprovalMessage } from './ApprovalMessage';
import { AssistantDetails } from './AssistantDetails';
import { MessageMeta } from './MessageMeta';
import { PromptEditor } from './PromptEditor';
import { TaskCard } from './TaskCard';
import { MessageToolCards } from './ToolCards';
import { MessageTripCards } from './TripCards';
import { ThinkingIndicator } from './ThinkingIndicator';

export interface MessageActions {
  onExecutePlan: (summary: string) => void;
  onOpenImage: (url: string) => void;
  onRegenerate?: (messageId: string) => void;
  /** Rigenera la risposta con il provider di ripiego, che riceve i ricordi esclusi (SENSITIVITY_DESIGN 9.7). */
  onAnswerLocally?: (messageId: string, provider: string) => void;
  /** Rifà l'ultima risposta con il provider scelto, da cui il turno aveva ripiegato (SENSITIVITY_DESIGN 9.10). */
  onRedoWithProvider?: (messageId: string, redo: ProviderRedo) => void;
  onEditPrompt?: (messageId: string, edit: PromptEdit) => void;
  onSwitchVersion?: (messageId: string, index: number) => void;
  onApprovalResolved?: (requestId: string, action: string, res?: ResolveApprovalResponse) => void;
  onInspect?: (messageId: string) => void;
  /** La conversazione rilegge la cronologia: un task finito o fermo su un'approvazione, o una richiesta decisa altrove. */
  onTaskFinished?: () => void;
  /** Legge un messaggio ad alta voce, o smette se è quello in lettura. Assente = il server non ha una voce. */
  onSpeak?: (message: FormattedMessage) => void;
  speaking?: Speaking | null;
  /** Un pulsante di un blocco di `show_ui`. Assente = ora non si sceglie (coda, chiamata, conversazione non verificata). */
  onChoose?: (blockId: string, option: { id: string; label: string }) => void;
  chosenOptions?: ReadonlyMap<string, string>;
  /** Le risposte a un pulsante, che non si rigenerano. */
  chosenAnswers?: ReadonlySet<string>;
  /** La conversazione aperta è in incognito: ciò che chiede a un server esterno non parte da solo. */
  incognito?: boolean;
}

interface ChatMessageProps {
  message: FormattedMessage;
  /** Ultimo messaggio della conversazione, quello eventualmente in generazione. */
  isLast: boolean;
  isLoading: boolean;
  isPaused: boolean;
  actions: MessageActions;
  models: ModelCatalog;
  editDefaults: { mode: AgentMode | 'auto'; model: ModelRef | null };
}

const bubbleClass = (msg: FormattedMessage) =>
  msg.sender === 'user'
    ? 'glass-bubble-user text-userBubble-text rounded-tr-none shadow-md'
    : msg.isError
    ? 'bg-rose-950/70 border border-rose-800/80 text-rose-200 rounded-tl-none'
    : 'glass-bubble-agent text-fg border border-border rounded-tl-none shadow-xs';

const avatarClass = (msg: FormattedMessage) =>
  msg.sender === 'user'
    ? 'bg-accent text-accent-contrast shadow-md shadow-accent/25'
    : msg.isError
    ? STATUS_FILL.danger
    : 'bg-panel border border-border text-accent-text';

export const ChatMessage: React.FC<ChatMessageProps> = ({
  message: msg,
  isLast,
  isLoading,
  isPaused,
  actions,
  models,
  editDefaults,
}) => {
  const [isEditing, setIsEditing] = useState(false);
  const { copied, copy } = useCopyFeedback();
  const isUser = msg.sender === 'user';
  const redo = isUser ? null : providerRedo(msg);
  const isGenerating = isLoading && isLast;
  // Un ragionamento o un testo di soli spazi non riempie la bolla (ReasoningBlock non li mostra): si aspetta ancora
  const hasReasoning = hasText(msg.reasoning_content);
  const hasBlocks = Boolean(msg.ui_blocks?.length);
  const isWaiting = isGenerating && !hasText(msg.content) && !hasReasoning && !hasBlocks;
  // La riconnessione o il tool in corso, nell'indicatore di attesa; col testo già arrivato, in una riga sotto
  const activity = isGenerating ? waitLabel(msg) : null;
  const request = isUser ? null : approvalRequest(msg);
  // I pulsanti valgono solo sull'ultima risposta, a turno finito: dopo, la conversazione è andata avanti
  const choose = isLast && !isLoading ? actions.onChoose : undefined;
  const fromChoice = actions.chosenAnswers?.has(msg.id) ?? false;

  if (request) {
    return <ApprovalMessage message={msg} request={request} isLoading={isLoading} isGenerating={isGenerating} actions={actions} />;
  }

  const userContent = isEditing ? (
    <PromptEditor
      message={msg}
      defaults={editDefaults}
      models={models}
      onCancel={() => setIsEditing(false)}
      onSubmit={(edit) => {
        actions.onEditPrompt?.(msg.id, edit);
        setIsEditing(false);
      }}
    />
  ) : (
    <div className="relative group/userbubble">
      {msg.images && msg.images.length > 0 && (
        <div className="flex flex-wrap gap-2 mb-2">
          {msg.images.map((img, idx) => (
            <button
              type="button"
              key={idx}
              onClick={() => actions.onOpenImage(img)}
              className="relative group/thumb cursor-pointer rounded-xl overflow-hidden border border-white/20 shadow-md hover:scale-[1.02] transition-transform duration-150 bg-black/20"
              title="Clicca per ingrandire"
              aria-label={`Ingrandisci l'allegato ${idx + 1}`}
            >
              <img src={img} alt="" className="max-h-48 max-w-[220px] sm:max-w-[280px] object-cover rounded-xl" />
              {/* Solo un suggerimento: il pulsante è l'immagine, che su un telefono si tocca senza */}
              <div className="pointer-events-none absolute inset-0 bg-black/30 opacity-0 group-hover/thumb:opacity-100 group-focus-visible/thumb:opacity-100 transition-opacity flex items-center justify-center text-white">
                <Maximize2 size={16} className="drop-shadow-soft" />
              </div>
            </button>
          ))}
        </div>
      )}
      {msg.task_id && <p className="text-[10px] uppercase tracking-wide opacity-80 mb-0.5 pr-12">nota per il task</p>}
      {msg.chosen && <p className="text-[10px] uppercase tracking-wide opacity-80 mb-0.5 pr-12">pulsante scelto</p>}
      <div className="whitespace-pre-wrap font-sans pr-12">{msg.content}</div>
      <div className="absolute top-0 right-0 flex items-center gap-0.5 can-hover:opacity-0 group-hover/userbubble:opacity-100 focus-within:opacity-100 transition-opacity">
        <button
          type="button"
          onClick={() => copy(msg.content)}
          className="p-1 rounded-sm text-userBubble-text hover:bg-white/10 transition cursor-pointer"
          title="Copia prompt"
        >
          {copied ? <Check size={12} /> : <Copy size={12} />}
        </button>
        {!isLoading && !msg.chosen && actions.onEditPrompt && (
          <button
            type="button"
            onClick={() => setIsEditing(true)}
            className="p-1 rounded-sm text-userBubble-text hover:bg-white/10 transition cursor-pointer"
            title="Modifica prompt"
          >
            <Pencil size={12} />
          </button>
        )}
      </div>
    </div>
  );

  const assistantContent = isWaiting ? (
    <ThinkingIndicator label={activity ?? undefined} />
  ) : (
    <>
      {hasReasoning && (
        <ReasoningBlock content={msg.reasoning_content!} isStreaming={isGenerating && !msg.content} />
      )}
      {/* Le interfacce di `show_ui` stanno sopra il testo (M1_SHOW_UI_CONTRACT.md, 4) */}
      <MessageUiBlocks blocks={msg.ui_blocks ?? undefined} chosen={actions.chosenOptions} onChoose={choose} />
      {msg.task ? (
        <TaskCard taskRef={msg.task} text={msg.content} onFinished={actions.onTaskFinished} onNeedsInput={actions.onTaskFinished} />
      ) : (
        msg.content && <MarkdownRenderer content={msg.content} />
      )}
      {activity && (
        <p role="status" className="mt-2 text-xs text-fg-muted flex items-center gap-1.5">
          <span className="w-1.5 h-1.5 rounded-full bg-accent animate-pulse" aria-hidden="true" />
          {activity}
        </p>
      )}
    </>
  );

  return (
    <div className={`flex gap-2.5 sm:gap-3 max-w-3xl ${isUser ? 'ml-auto flex-row-reverse' : 'mr-auto'}`}>
      <div
        className={`w-7 h-7 sm:w-8 sm:h-8 rounded-full flex items-center justify-center shrink-0 shadow-xs mt-0.5 ${avatarClass(msg)}`}
      >
        {isUser ? <User size={14} /> : <Bot size={14} />}
      </div>

      {/* min-w-0: la colonna si stringe fino alla riga anche con un URL lungo, che va a capo (overflow-wrap:anywhere) */}
      <div className="flex flex-col stack-y-1.5 min-w-0 max-w-[85vw] sm:max-w-xl">
        <div className={`px-3.5 py-2.5 sm:px-4 sm:py-3 rounded-2xl text-xs sm:text-sm leading-relaxed sm:leading-5 [overflow-wrap:anywhere] ${bubbleClass(msg)}`}>
          {isUser ? (
            userContent
          ) : (
            <>
              {assistantContent}
              {/* I dati che il turno ha letto (W25): eventi del calendario, stato dei container. Prima dei file: sono la risposta, i file ne sono un prodotto */}
              {!isWaiting && <MessageToolCards trace={msg.execution_trace} />}
              {/* I viaggi calcolati, con la mappa (TRIP_CARD_CONTRACT.md) */}
              {!isWaiting && <MessageTripCards trace={msg.execution_trace} incognito={actions.incognito} />}
              {/* I file che il turno ha salvato (W24): una scheda ciascuno, con anteprima e download */}
              {!isWaiting && <MessageArtifacts trace={msg.execution_trace} />}
              <AssistantDetails
                message={msg}
                isLoading={isLoading}
                onExecutePlan={actions.onExecutePlan}
                onAnswerLocally={
                  !fromChoice && actions.onAnswerLocally && msg.memory_withheld?.local_provider
                    ? () => actions.onAnswerLocally?.(msg.id, msg.memory_withheld!.local_provider!)
                    : undefined
                }
                onRedo={!fromChoice && redo && isLast && actions.onRedoWithProvider ? () => actions.onRedoWithProvider?.(msg.id, redo) : undefined}
              />
            </>
          )}
        </div>

        {!isWaiting && (
          <MessageMeta
            message={msg}
            showPaused={isGenerating && isPaused}
            isLoading={isLoading}
            copied={copied}
            onCopy={() => copy(msg.content)}
            onSwitchVersion={actions.onSwitchVersion}
            onRegenerate={fromChoice ? undefined : actions.onRegenerate}
            onInspect={actions.onInspect}
            onSpeak={actions.onSpeak && !isGenerating ? () => actions.onSpeak?.(msg) : undefined}
            speaking={actions.speaking?.id === msg.id ? actions.speaking.state : null}
          />
        )}
      </div>
    </div>
  );
};
