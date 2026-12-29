import type { ChatResponse, FormattedMessage, AgentMode } from '../api/chat';

/**
 * Converts a raw ChatResponse into a normalized FormattedMessage for the UI.
 */
export function adaptChatResponseToMessage(
  response: ChatResponse
): FormattedMessage {
  const timestamp = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  const rawText = response.response || '(Nessun contenuto restituito)';

  // Clean prompt artifacts if present
  const cleanedText = rawText
    .replace(/\[Mode:\s*[A-Za-z]+\]\n?/i, '')
    .trim();

  // Normalize mode string to AgentMode union if valid
  const normalizedMode = (
    ['chat', 'ask', 'act', 'plan'].includes(response.mode?.toLowerCase())
      ? response.mode.toLowerCase()
      : response.mode
  ) as AgentMode;

  return {
    id: `msg_${Date.now()}_${Math.random().toString(36).substring(2, 7)}`,
    sender: 'assistant',
    content: cleanedText,
    timestamp,
    mode: normalizedMode,
    tool_used: response.tool_used,
    reasoning: response.execution_trace?.find((t) => t.reasoning)?.reasoning,
    plan_steps: response.plan_steps?.map((s) => s.replace(/^\d+[.)]\s*/, '').trim()),
    plan_structure: response.plan_structure,
    execution_trace: response.execution_trace,
    ui_blocks: response.ui_blocks ?? undefined,
    rollback_trace: response.rollback_trace,
    reasoning_content: response.reasoning_content,
    web_prefetch: response.web_prefetch,
    metrics: response.metrics,
    provider: response.provider,
    model: response.model,
    isError: Boolean(response.error),
    approval_required: response.approval_required,
    request_id: response.request_id,
    approval_prompt: response.approval_prompt,
    command_preview: response.command_preview,
    command_prefix: response.command_prefix,
    risk_reason: response.risk_reason,
    expires_at: response.expires_at,
    question: response.question,
    auto_review: response.auto_review,
    security_mode: response.security_mode,
    sensitivity: response.sensitivity,
    fallbacks: response.fallbacks,
    memory_withheld: response.memory_withheld,
    task: response.task,
    task_id: response.task_id ?? response.task?.task_id,
    // Solo se vero: cambiando versione del messaggio la riga non deve sparire
    ...(response.incognito_lost ? { incognito_lost: true } : {}),
    ...(response.replaces_message_id ? { replaces_message_id: response.replaces_message_id } : {}),
  };
}
