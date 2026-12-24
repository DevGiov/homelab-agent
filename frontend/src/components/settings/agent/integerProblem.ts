/** Un numero intero nell'intervallo (o `0`, se `zero`): il messaggio d'errore, o `null`. */
export function integerProblem(text: string, min: number, max: number, zero = false): string | null {
  const t = text.trim();
  const n = Number(t);
  if (/^\d+$/.test(t) && ((n >= min && n <= max) || (zero && n === 0))) return null;
  return zero ? `Scrivi 0 (spento) o un numero intero da ${min} a ${max}.` : `Scrivi un numero intero da ${min} a ${max}.`;
}
