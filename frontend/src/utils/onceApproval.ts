// Le richieste che valgono una volta sola (cose protette, `command_prefix` = `once:...`) scadono in 2 minuti, e il conto
// alla rovescia non si fida dell'orologio del browser: conta il tempo passato da quando la richiesta è arrivata qui, con un
// orologio che non si sposta (`performance.now`), a partire dalla durata che dice il server.

/** Come `ONCE_TTL_SECONDS` del backend: vale se la richiesta non porta `created_at` ed `expires_at`. */
export const ONCE_TTL_SECONDS = 120;

/** Azioni che ogni volta chiedono a una persona: per loro "in questa chat" e "sempre" non esistono (`ALWAYS_ASK` del backend). */
export const alwaysAsks = (toolName?: string | null) => toolName === 'start_external_task';

export const isOnce = (commandPrefix?: string | null) => Boolean(commandPrefix?.startsWith('once:'));

/** Un'azione su una cosa della casa (`things_act`): la sua anteprima è la frase da mostrare. */
export const isThingApproval = (toolName?: string | null, commandPrefix?: string | null) =>
  toolName === 'things_act' || Boolean(commandPrefix?.replace(/^once:/, '').startsWith('thing:'));

/** Quanto dura la richiesta, secondo le due date del server: la differenza non dipende dall'orologio di qui. */
export function onceTtlSeconds(createdAt?: string | null, expiresAt?: string | null): number {
  const seconds = (Date.parse(expiresAt ?? '') - Date.parse(createdAt ?? '')) / 1000;
  return Number.isFinite(seconds) && seconds > 0 ? seconds : ONCE_TTL_SECONDS;
}

// id -> scadenza sull'orologio di `performance`. Fuori dai componenti: una scheda ridisegnata da capo (si cambia
// conversazione e si torna) non ricomincia il conto
const deadlines = new Map<string, number>();

/** Alla richiesta restano al più `seconds`. Un'indicazione successiva può solo accorciare. */
export function noteTimeLeft(requestId: string, seconds: number): void {
  const deadline = performance.now() + Math.max(0, seconds) * 1000;
  const known = deadlines.get(requestId);
  if (known === undefined || deadline < known) deadlines.set(requestId, deadline);
}

export function timeLeft(requestId: string): number {
  const deadline = deadlines.get(requestId);
  return deadline === undefined ? ONCE_TTL_SECONDS : Math.max(0, Math.ceil((deadline - performance.now()) / 1000));
}
