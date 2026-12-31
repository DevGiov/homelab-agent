import { countUnreadWatches } from '../api/watches';
import { usePolledCount } from './usePolledCount';

// Aprire la scheda degli avvisi azzera il numero: chi lo mostra lo rilegge
const CHANGED = 'watches-changed';

export const notifyWatchesChanged = () => window.dispatchEvent(new Event(CHANGED));

function subscribe(listener: () => void): () => void {
  window.addEventListener(CHANGED, listener);
  return () => window.removeEventListener(CHANGED, listener);
}

const read = () => countUnreadWatches().then(({ unread }) => unread);

/** Quanti messaggi degli avvisi non si sono ancora visti qui. */
export const useUnreadWatches = (): number => usePolledCount(read, subscribe);
