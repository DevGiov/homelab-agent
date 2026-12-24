// Il numero delle proposte in attesa cambia anche da dentro la pagina (una accettata o scartata): chi lo mostra lo rilegge.
const CHANGED = 'proposals-changed';

export const notifyProposalsChanged = () => window.dispatchEvent(new Event(CHANGED));

export function subscribeProposalsChanged(listener: () => void): () => void {
  window.addEventListener(CHANGED, listener);
  return () => window.removeEventListener(CHANGED, listener);
}
