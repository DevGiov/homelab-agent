/**
 * Che cosa fa Invio in un campo dove si scrive un messaggio.
 *
 * - Schermo tattile: va sempre a capo, si manda con il pulsante. Quelle tastiere non hanno Maiusc+Invio.
 * - Tastiera: manda. Va a capo con Maiusc+Invio, e da solo dove il testo è chiaramente a metà: un blocco di codice aperto,
 *   una riga che finisce con i due punti, una voce di elenco (la nuova riga porta il suo segno; su una voce vuota lo toglie).
 * - Ctrl+Invio o Cmd+Invio: manda sempre.
 *
 * La punteggiatura di fine frase non conta: un punto chiude tanto una riga quanto un messaggio.
 */
export type EnterAction =
  | { kind: 'send' }
  /** Il campo fa da sé: un a capo, o la conferma di una parola composta. */
  | { kind: 'native' }
  /** Sostituisce il testo da `from` al cursore. */
  | { kind: 'insert'; from: number; text: string };

export interface EnterPress {
  shift: boolean;
  /** Ctrl o Cmd. */
  command: boolean;
  composing: boolean;
  touch: boolean;
}

const ITEM = /^(\s*)(?:([-*+•])|(\d{1,3})([.)]))(\s+)(\[[ xX]\]\s+)?(.*)$/;
const FENCE = /^\s*(```|~~~)/;

/** Il cursore è dentro un blocco di codice aperto e non ancora chiuso. */
function inCode(before: string): boolean {
  let open: string | null = null;
  for (const line of before.split('\n')) {
    const mark = FENCE.exec(line)?.[1];
    if (mark === undefined) continue;
    if (open === null) open = mark;
    else if (open === mark) open = null;
  }
  return open !== null;
}

export function enterAction(text: string, start: number, end: number, press: EnterPress): EnterAction {
  if (press.composing) return { kind: 'native' };
  if (press.command) return { kind: 'send' };
  const before = text.slice(0, start);
  if (inCode(before)) return { kind: 'native' };

  const lineStart = before.lastIndexOf('\n') + 1;
  const line = before.slice(lineStart);
  const item = ITEM.exec(line);
  if (item && start === end) {
    const [, indent, bullet, number, dot, space, box, content] = item;
    const rest = text.slice(start).split('\n', 1)[0];
    // Una voce vuota chiude l'elenco: il segno sparisce, e l'Invio dopo manda
    if (!content.trim() && !rest.trim()) return { kind: 'insert', from: lineStart, text: '' };
    if (content.trim()) return { kind: 'insert', from: start, text: `\n${indent}${bullet ?? `${Number(number) + 1}${dot}`}${space}${box ? '[ ] ' : ''}` };
  }
  if (press.touch || press.shift || /:\s*$/.test(line)) return { kind: 'native' };
  return { kind: 'send' };
}

/** Scrive nel campo come se l'avesse fatto l'utente: React lo vede e, dove il browser lo permette, Annulla lo toglie. */
export function typeInto(field: HTMLTextAreaElement, from: number, text: string) {
  const end = field.selectionEnd;
  field.setSelectionRange(from, end);
  const command = text ? 'insertText' : 'delete';
  if (from === end && !text) return;
  if (typeof document.execCommand === 'function' && document.execCommand(command, false, text)) return;
  field.setRangeText(text, from, end, 'end');
  field.dispatchEvent(new Event('input', { bubbles: true }));
}
