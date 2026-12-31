// Il messaggio di una richiesta di approvazione: al posto del suo testo (tecnico, non si mostra mai) c'è la scheda.
import React from 'react';
import { Bot } from 'lucide-react';
import type { FormattedMessage } from '../../api/chat';
import { approvalDecision, type ApprovalRequestInfo } from '../../utils/approvalCard';
import { hasText, waitLabel } from '../../utils/chatMessages';
import { MessageArtifacts } from '../automations/artifacts/ArtifactCard';
import { MessageUiBlocks } from '../ui-blocks/MessageUiBlocks';
import { InlineApprovalCard } from '../InlineApprovalCard';
import ReasoningBlock from '../ReasoningBlock';
import { AssistantDetails } from './AssistantDetails';
import type { MessageActions } from './ChatMessage';
import { MessageMeta } from './MessageMeta';
import { MessageToolCards } from './ToolCards';
import { MessageTripCards } from './TripCards';

interface ApprovalMessageProps {
  message: FormattedMessage;
  request: ApprovalRequestInfo;
  isLoading: boolean;
  isGenerating: boolean;
  actions: MessageActions;
}

const noCopy = () => {};

export const ApprovalMessage: React.FC<ApprovalMessageProps> = ({ message: msg, request, isLoading, isGenerating, actions }) => {
  // Ciò che il turno aveva fatto prima di fermarsi resta sotto la scheda; il passo in attesa è la scheda
  const before = msg.execution_trace?.filter((step) => step.request_id !== request.requestId) ?? [];
  const beside: FormattedMessage = {
    ...msg,
    content: '',
    execution_trace: before.length ? before : undefined,
    reasoning: before.length ? msg.reasoning : undefined,
  };
  const activity = isGenerating ? waitLabel(msg) : null;
  const meta = (
    <MessageMeta
      message={beside}
      showPaused={false}
      isLoading={isLoading}
      copied={false}
      onCopy={noCopy}
      onSwitchVersion={actions.onSwitchVersion}
      onInspect={actions.onInspect}
    />
  );

  return (
    <>
      <InlineApprovalCard
        // Un'altra richiesta nello stesso messaggio è un'altra scheda
        key={request.requestId}
        {...request}
        decision={approvalDecision(msg)}
        busy={isLoading}
        onStale={actions.onTaskFinished}
        // Il messaggio non si muta: chi ha lo stato (useChat) segna la richiesta decisa
        onResolved={(action, res) => actions.onApprovalResolved?.(request.requestId, action, res)}
        avatar={
          <div className="w-7 h-7 sm:w-8 sm:h-8 rounded-full flex items-center justify-center shrink-0 shadow-xs mt-0.5 bg-panel border border-border text-accent-text">
            <Bot size={14} />
          </div>
        }
      >
        {hasText(msg.reasoning_content) && <ReasoningBlock content={msg.reasoning_content!} isStreaming={false} />}
        {activity && (
          <p role="status" className="text-xs text-fg-muted">
            {activity}
          </p>
        )}
        {/* Ferma su una conferma la conversazione aspetta quella: un pulsante non conferma niente */}
        <MessageUiBlocks blocks={msg.ui_blocks ?? undefined} chosen={actions.chosenOptions} />
        <MessageToolCards trace={beside.execution_trace} />
        <MessageTripCards trace={beside.execution_trace} incognito={actions.incognito} />
        <MessageArtifacts trace={beside.execution_trace} />
        <AssistantDetails message={beside} isLoading={isLoading} onExecutePlan={actions.onExecutePlan} />
        {meta}
      </InlineApprovalCard>
      {/* Deciso, resta la riga; le versioni precedenti della risposta si raggiungono ancora */}
      {approvalDecision(msg) && (msg.versions?.length ?? 0) > 1 && <div className="max-w-3xl mr-auto pl-9 sm:pl-11">{meta}</div>}
    </>
  );
};
