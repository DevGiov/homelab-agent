import type { FormattedMessage } from '../api/chat';
import type { CompactionNote as Note } from '../api/threadContext';
import type { ChatItem } from './taskBlocks';

/**
 * Dove va ogni nota di ripiegamento: dopo il messaggio che cita. Quelle il cui messaggio non c'è (più) vanno in fondo,
 * prima della coda. Un blocco di task porta le note dei suoi messaggi dopo di sé.
 */
export function placeCompactions(messages: FormattedMessage[], items: ChatItem[], compactions: Note[]) {
  const ids = new Set(messages.map((m) => m.id));
  const blockIds = (item: ChatItem): string[] =>
    item.kind === 'message'
      ? [item.message.id]
      : [item.block.card, ...item.block.approvals, ...(item.block.result ? [item.block.result] : []), ...item.block.others].map((m) => m.id);
  const after = new Map<number, Note[]>();
  const stray: Note[] = [];
  for (const note of compactions) {
    const at = note.after_message_id && ids.has(note.after_message_id)
      ? items.findIndex((item) => blockIds(item).includes(note.after_message_id as string))
      : -1;
    if (at < 0) stray.push(note);
    else after.set(at, [...(after.get(at) ?? []), note]);
  }
  return { after, stray };
}
