// Gli appunti cambiano anche da dentro la pagina: chi ne mostra il numero lo rilegge.
const CHANGED = 'notes-changed';

export const notifyNotesChanged = () => window.dispatchEvent(new Event(CHANGED));

export function subscribeNotesChanged(listener: () => void): () => void {
  window.addEventListener(CHANGED, listener);
  return () => window.removeEventListener(CHANGED, listener);
}
