import type { FormattedMessage, MessageVersion } from './chat';
import { ApiError, http } from './http';
import type { SensitivityLevel } from '../utils/sensitivity';
import type { TaskSummary } from './tasks';

export interface ThreadItem {
  thread_id: string;
  title?: string;
  last_message: string | null;
  checkpoint_count: number;
  is_active?: boolean;
  /** Messaggi in coda del thread. */
  queued?: number;
  /** Modalità della conversazione (app/memory/chat_modes.py). */
  isolated?: boolean;
  clean?: boolean;
  /** Solo nel client: conversazione in incognito, che il backend non salva e l'elenco non mostra. */
  incognito?: boolean;
}

export interface ThreadModes {
  isolated: boolean;
  clean: boolean;
  /** Fatti, episodi e procedure proposte che vengono solo da questa conversazione. */
  remembered: number;
  /** Solo nella risposta al cambio: quanti ne sono stati dimenticati. */
  forgotten?: number;
}

export interface ThreadModesChange {
  isolated?: boolean;
  clean?: boolean;
  /** Conta solo insieme a `isolated: true`. */
  forget?: boolean;
}

/** Un messaggio in attesa che il turno in corso finisca (non ancora salvato nella conversazione). */
export interface QueuedItem {
  queue_id: string;
  task: string;
  created_at?: string;
  /** Numero di immagini allegate. */
  images?: number;
}

export interface ThreadDetails {
  thread_id: string;
  title?: string;
  checkpoint_count?: number;
  messages?: FormattedMessage[];
  is_active?: boolean;
  is_paused?: boolean;
  /** Coda del thread, nell'ordine di partenza. */
  queued?: QueuedItem[];
  active_snapshot?: any;
  /** Livello minimo scelto per la conversazione; null = pubblico. */
  sensitivity_level?: SensitivityLevel | null;
  /** Il modello scelto per la conversazione, con il suo provider. */
  provider?: string | null;
  model?: string | null;
  isolated?: boolean;
  clean?: boolean;
  /** Task della conversazione non finiti, più quelli finiti nell'ultima ora. */
  tasks?: TaskSummary[];
}

const threadPath = (threadId: string) => `/threads/${encodeURIComponent(threadId)}`;

export function listThreads(): Promise<ThreadItem[]> {
  return http.get('/threads');
}

export function getThreadDetails(threadId: string): Promise<ThreadDetails> {
  return http.get(threadPath(threadId));
}

export function setThreadSensitivity(
  threadId: string,
  level: SensitivityLevel
): Promise<{ thread_id: string; sensitivity_level: SensitivityLevel; previous: SensitivityLevel }> {
  return http.put(`${threadPath(threadId)}/sensitivity`, { level });
}

export function getThreadModes(threadId: string): Promise<ThreadModes> {
  return http.get(`${threadPath(threadId)}/modes`);
}

export function setThreadModes(threadId: string, change: ThreadModesChange): Promise<ThreadModes> {
  return http.patch(`${threadPath(threadId)}/modes`, change);
}

/** Cancella subito dalla memoria del backend una conversazione in incognito (204 anche se non c'era). */
export function deleteIncognito(threadId: string): Promise<void> {
  return http.delete(`/incognito/${encodeURIComponent(threadId)}`);
}

/** Toglie un messaggio dalla coda. 404 (`not_queued`): è già partito o tolto, quindi per la UI è tolto. */
export async function removeQueuedMessage(threadId: string, queueId: string): Promise<void> {
  try {
    await http.delete(`${threadPath(threadId)}/queue/${encodeURIComponent(queueId)}`);
  } catch (err) {
    if (!(err instanceof ApiError && err.status === 404)) throw err;
  }
}

export function deleteThread(threadId: string): Promise<{ status: string }> {
  return http.delete(threadPath(threadId));
}

export function deleteAllThreads(): Promise<{ status: string }> {
  return http.delete('/threads');
}

// Versioni dei messaggi: persistenza best effort, la UI le ha già applicate in locale

export async function switchMessageVersion(threadId: string, messageId: string, versionIndex: number): Promise<void> {
  try {
    await http.post(`${threadPath(threadId)}/messages/${messageId}/version`, { version_index: versionIndex });
  } catch (err) {
    console.warn('Indice di versione non salvato sul backend:', err);
  }
}

export async function saveMessageVersions(
  threadId: string,
  messageId: string,
  versions: MessageVersion[],
  versionIndex: number
): Promise<void> {
  try {
    await http.post(`${threadPath(threadId)}/messages/${messageId}/versions_data`, {
      versions,
      version_index: versionIndex,
    });
  } catch (err) {
    console.warn('Versioni non salvate sul backend:', err);
  }
}
