// Il contesto di una conversazione (backend: app/api/routes/thread_context.py, W23): riassunto, "Compatta ora", note di
// ripiegamento, nuova chat dal riassunto.
import { http } from './http';

/** Un ripiegamento dei messaggi vecchi nel riassunto, da solo (`auto`) o a mano (`manual`). */
export interface CompactionNote {
  id: number;
  /** ISO, UTC. */
  at: string;
  trigger: 'auto' | 'manual';
  /** Quanti messaggi ha ripiegato questa volta. */
  folded: number;
  /** Quanti messaggi copre il riassunto dopo. */
  covered: number;
  /** L'ultimo messaggio salvato quando è successo: la nota sta subito dopo. */
  after_message_id: string | null;
  summary: string;
}

export interface ThreadSummary {
  text: string;
  covered: number;
  updated_at: string | null;
  /** Etichetta di sensibilità del riassunto; null = nessuna salvata. */
  sensitivity: string | null;
}

export interface ThreadContext {
  thread_id: string;
  summary: ThreadSummary | null;
  /** Messaggi della conversazione che l'agente vede (senza errori e messaggi vuoti). */
  messages: number;
  unsummarized: number;
  /** Quanti messaggi restano fuori dal riassunto dopo "Compatta ora". */
  keep: number;
  autocompact: { enabled: boolean; threshold: number };
  compactions: CompactionNote[];
}

export interface CompactResult {
  compacted: boolean;
  folded: number;
  covered: number;
  summary: string;
  compaction: CompactionNote | null;
  context: ThreadContext;
}

const path = (threadId: string, rest: string) => `/threads/${encodeURIComponent(threadId)}/${rest}`;

export const getThreadContext = (threadId: string): Promise<ThreadContext> => http.get(path(threadId, 'context'));

export const compactThread = (threadId: string): Promise<CompactResult> => http.post(path(threadId, 'compact'));

export const saveThreadSummary = (threadId: string, summary: string): Promise<ThreadContext> =>
  http.put(path(threadId, 'summary'), { summary });

/** Toglie il riassunto: i messaggi che copriva tornano nella finestra. */
export const resetThreadSummary = (threadId: string): Promise<ThreadContext> => http.delete(path(threadId, 'summary'));

export const newChatFromSummary = (threadId: string): Promise<{ thread_id: string; title: string }> =>
  http.post(path(threadId, 'new-from-summary'));
