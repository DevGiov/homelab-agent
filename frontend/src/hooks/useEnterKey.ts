import type { KeyboardEvent } from 'react';
import { enterAction, typeInto } from '../utils/enterKey';
import { useMediaQuery } from './useMediaQuery';

/** Invio in un campo di messaggio (`utils/enterKey`): le proprietà da dare alla textarea, e se si scrive su uno schermo tattile. */
export function useEnterKey(send: () => void) {
  const touch = useMediaQuery('(hover: none) and (pointer: coarse)');
  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key !== 'Enter' || e.altKey) return;
    const field = e.currentTarget;
    const action = enterAction(field.value, field.selectionStart, field.selectionEnd, {
      shift: e.shiftKey,
      command: e.ctrlKey || e.metaKey,
      // 229: Safari segna così l'Invio che conferma una parola composta, dopo aver già chiuso la composizione
      composing: e.nativeEvent.isComposing || e.keyCode === 229,
      touch,
    });
    if (action.kind === 'native') return;
    e.preventDefault();
    if (action.kind === 'send') send();
    else typeInto(field, action.from, action.text);
  };
  return { touch, field: { onKeyDown, enterKeyHint: touch ? ('enter' as const) : ('send' as const) } };
}
