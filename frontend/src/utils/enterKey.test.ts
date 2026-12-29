import { describe, expect, it } from 'vitest';
import { enterAction, type EnterPress } from './enterKey';

const press = (extra: Partial<EnterPress> = {}): EnterPress => ({ shift: false, command: false, composing: false, touch: false, ...extra });
/** `|` è il cursore. */
const at = (marked: string, extra?: Partial<EnterPress>) => {
  const cursor = marked.indexOf('|');
  return enterAction(marked.replace('|', ''), cursor, cursor, press(extra));
};
const inserted = (marked: string, extra?: Partial<EnterPress>) => {
  const action = at(marked, extra);
  return action.kind === 'insert' ? action.text : action.kind;
};

describe('enterAction', () => {
  it.each(['ciao|', 'Una frase finita.|', 'riga uno\nriga due|', '3.5 gradi|', '-5 gradi|', '1 ok, 2 b|', 'alle 10:30|'])('con la tastiera manda: %s', (text) => {
    expect(at(text).kind).toBe('send');
  });

  it.each(['ciao|', 'Una frase finita.|', '/compact|'])('su uno schermo tattile va a capo: %s', (text) => {
    expect(at(text, { touch: true }).kind).toBe('native');
  });

  it('Maiusc va a capo, Ctrl o Cmd mandano ovunque, una composizione resta al campo', () => {
    expect(at('ciao|', { shift: true }).kind).toBe('native');
    for (const text of ['ciao|', '- voce|', '```\ncodice|', 'elenco:|']) {
      expect(at(text, { command: true }).kind).toBe('send');
      expect(at(text, { command: true, touch: true }).kind).toBe('send');
      expect(at(text, { composing: true, command: true }).kind).toBe('native');
    }
  });

  it('dopo i due punti e in un blocco di codice aperto va a capo; chiuso il blocco, manda', () => {
    expect(at('Mi servono:|').kind).toBe('native');
    expect(at('Guarda:\n```python\nprint(1)|').kind).toBe('native');
    expect(at('```\n- voce|').kind).toBe('native'); // nel codice un trattino non è un elenco
    expect(at('```\nprint(1)\n```|').kind).toBe('send');
  });

  it('una voce di elenco continua con il suo segno, anche rientrata, numerata o da spuntare', () => {
    expect(inserted('- latte|')).toBe('\n- ');
    expect(inserted('  * pane|')).toBe('\n  * ');
    expect(inserted('9. nove|')).toBe('\n10. ');
    expect(inserted('2) due|')).toBe('\n3) ');
    expect(inserted('- [x] fatto|')).toBe('\n- [ ] ');
    expect(inserted('- latte|', { touch: true })).toBe('\n- ');
    expect(inserted('- latte|', { shift: true })).toBe('\n- ');
  });

  it('una voce vuota chiude l\'elenco, e l\'Invio dopo manda', () => {
    expect(at('- latte\n- |')).toEqual({ kind: 'insert', from: 8, text: '' });
    expect(at('- latte\n|').kind).toBe('send');
  });
});
