/** Cifre esadecimali casuali. Non `randomUUID`, che le pagine servite in http non hanno. */
export function randomHex(bytes: number): string {
  return Array.from(crypto.getRandomValues(new Uint8Array(bytes)), (b) => b.toString(16).padStart(2, '0')).join('');
}

/** L'id di una conversazione nuova. Il solo millisecondo non basta: due aperte nello stesso istante sarebbero la stessa. */
export const newThreadId = (): string => `thread_${Date.now()}_${randomHex(6)}`;

/** L'id di un messaggio creato dalla pagina. Come per le conversazioni: due dello stesso millisecondo si confonderebbero, e
 * togliere o aggiornare l'uno toccherebbe anche l'altro. */
export const newMessageId = (prefix: string): string => `${prefix}_${Date.now()}_${randomHex(4)}`;
