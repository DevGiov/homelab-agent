/** Il recinto del blocco è chiuso? Durante lo streaming l'ultimo blocco non lo è finché non arriva la riga di chiusura. */
export function fenceIsClosed(content: string, start?: number, end?: number): boolean {
  if (start == null || end == null) return true;
  const lines = content.slice(start, end).split('\n');
  const opener = /^[\s>]*(`{3,}|~{3,})/.exec(lines[0]);
  if (opener === null) return true;
  if (lines.length < 2) return false;
  const closing = /^[\s>]*(`{3,}|~{3,})\s*$/.exec(lines[lines.length - 1]);
  return Boolean(closing && closing[1][0] === opener[1][0] && closing[1].length >= opener[1].length);
}
