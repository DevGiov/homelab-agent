// Immagini di altri host scaricate dal backend (W25): una richiesta per indirizzo, tenuta in memoria come `blob:`.
import { ApiError, getBlob } from '../api/http';

export type ProxiedImageResult = { url: string } | { error: string; message: string };

const CACHE_LIMIT = 100;
// Rifiuti che non cambiano riprovando; un errore di rete o del sito si riprova al prossimo disegno
const FINAL_REFUSALS = new Set(['host_not_allowed', 'blocked', 'not_an_image', 'too_large']);
// Una richiesta per indirizzo: durante lo streaming la risposta si ridisegna a ogni token
const cache = new Map<string, Promise<ProxiedImageResult>>();

async function load(src: string): Promise<ProxiedImageResult> {
  try {
    const blob = await getBlob('/media/image', { url: src });
    if (!blob.type.startsWith('image/')) return { error: 'not_an_image', message: "L'indirizzo non è un'immagine." };
    return { url: URL.createObjectURL(blob) };
  } catch (e) {
    const detail = e instanceof ApiError && e.detail && typeof e.detail === 'object' ? (e.detail as { code?: string }) : null;
    return { error: detail?.code ?? 'error', message: e instanceof Error ? e.message : 'Immagine non disponibile.' };
  }
}

export function proxiedImage(src: string): Promise<ProxiedImageResult> {
  let entry = cache.get(src);
  if (!entry) {
    if (cache.size >= CACHE_LIMIT) {
      const [oldest, promise] = cache.entries().next().value as [string, Promise<ProxiedImageResult>];
      cache.delete(oldest);
      void promise.then((r) => 'url' in r && URL.revokeObjectURL(r.url));
    }
    const loading = load(src);
    entry = loading;
    cache.set(src, loading);
    void loading.then((r) => {
      if ('error' in r && !FINAL_REFUSALS.has(r.error) && cache.get(src) === loading) cache.delete(src);
    });
  }
  return entry;
}

/** Per i test: svuota la cache. */
export function resetProxiedImages(): void {
  cache.clear();
}

