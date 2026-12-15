// Il misuratore del contesto (W23): numeri, colori e testi. I dati arrivano dalle metriche del turno (`context_usage`).
import type { ContextPartKey, ContextUsage, FormattedMessage } from '../api/chat';

/** Da questa quota della finestra il misuratore avvisa, e da questa è critico. */
export const WARNING_SHARE = 0.8;
export const CRITICAL_SHARE = 0.95;

export type ContextLevel = 'normal' | 'warning' | 'critical';

/** Token in forma breve: 850, 1,5k, 18k, 1,2M. */
export function formatTokens(tokens: number): string {
  if (!Number.isFinite(tokens) || tokens <= 0) return '0';
  if (tokens < 1000) return String(Math.round(tokens));
  if (tokens < 1_000_000) {
    const k = tokens / 1000;
    return `${k < 10 ? String(Math.round(k * 10) / 10).replace('.', ',') : Math.round(k)}k`;
  }
  return `${String(Math.round((tokens / 1_000_000) * 10) / 10).replace('.', ',')}M`;
}

/** La quota della finestra usata, 0-1 (può superare 1); null se la finestra non si conosce. */
export function contextShare(used: number, window: number | null | undefined): number | null {
  return window && window > 0 ? used / window : null;
}

export function contextLevel(share: number | null): ContextLevel {
  if (share === null) return 'normal';
  if (share >= CRITICAL_SHARE) return 'critical';
  if (share >= WARNING_SHARE) return 'warning';
  return 'normal';
}

/** Il testo del misuratore: "18k / 57k", o "18k" senza finestra. */
export function gaugeText(used: number, window: number | null | undefined): string {
  return window ? `${formatTokens(used)} / ${formatTokens(window)}` : formatTokens(used);
}

/** L'etichetta per i lettori di schermo, con i numeri. */
export function gaugeAriaLabel(used: number, window: number | null | undefined): string {
  const share = contextShare(used, window);
  return window && share !== null
    ? `Contesto: ${formatTokens(used)} token su ${formatTokens(window)}, ${Math.round(share * 100)}% della finestra`
    : `Contesto: ${formatTokens(used)} token; finestra del modello sconosciuta`;
}

export const PART_LABELS: Record<ContextPartKey, string> = {
  system_tools: 'Istruzioni e tool',
  profile: 'Profilo',
  summary: 'Riepilogo',
  recent: 'Messaggi recenti',
  memory: 'Ricordi richiamati',
  tool_results: 'Risultati dei tool',
  request: 'Richiesta',
};

/** L'ordine in cui si mostrano: dal più stabile al più variabile, come nel prompt. */
export const PART_ORDER: ContextPartKey[] = ['system_tools', 'profile', 'summary', 'recent', 'memory', 'tool_results', 'request'];

/** I blocchi noti con un valore, nell'ordine del prompt. */
export function partsOf(usage: ContextUsage): Array<{ key: ContextPartKey; label: string; tokens: number }> {
  return PART_ORDER.filter((key) => (usage.parts?.[key] ?? 0) > 0).map((key) => ({
    key,
    label: PART_LABELS[key],
    tokens: usage.parts[key] as number,
  }));
}

/** L'uso del contesto dell'ultima risposta che ce l'ha: quando si apre una conversazione, o arriva una metrica del turno. */
export function usageOf(messages: FormattedMessage[]): ContextUsage | null {
  for (let i = messages.length - 1; i >= 0; i--) {
    const usage = messages[i].sender === 'assistant' ? messages[i].metrics?.context_usage : undefined;
    if (usage) return usage;
  }
  return null;
}

/** "14:32" nell'ora locale, da un'ora ISO (UTC); vuoto se non si legge. */
export function clockOf(iso: string | null | undefined): string {
  if (!iso) return '';
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}

/**
 * Se i numeri dell'ultimo turno sono di prima di una compattazione a mano: allora il prompt del prossimo turno è più
 * piccolo e il misuratore lo dice finché non arriva un messaggio. Due segnali, perché nella chat aperta i messaggi hanno
 * ancora gli id del client: la nota viene subito dopo l'ultimo messaggio salvato (conversazione ricaricata), oppure la
 * nota è comparsa adesso e da allora il numero di messaggi non è cambiato. Una compattazione automatica avviene prima
 * della risposta e i suoi numeri la contano già.
 */
export function usageBeforeCompaction(
  latest: { trigger: string; after_message_id: string | null } | undefined,
  lastMessageId: string | undefined,
  messagesAtCompaction: number | null,
  messageCount: number,
): boolean {
  if (!latest || latest.trigger !== 'manual') return false;
  if (latest.after_message_id && latest.after_message_id === lastMessageId) return true;
  return messagesAtCompaction !== null && messagesAtCompaction === messageCount;
}

