import type { CatalogProvider, ModelDetail, ModelRef } from '../api/providers';
import type { ConfirmRequest } from '../components/ConfirmDialog';

/** Il caricamento in VRAM esiste solo per i motori locali compatibili OpenAI (llama.cpp): è lì che un modello ne scarica un altro. */
export function hasVram(provider: CatalogProvider): boolean {
  return !provider.cloud && provider.kind === 'openai_compat';
}

/** Il modello che occupa la GPU principale: uno persistente è caricato per un compito suo e non conta. */
export const mainLoadedModel = (models: ModelDetail[]): ModelDetail | undefined =>
  models.find((m) => m.is_loaded && !m.is_persistent);

/** Chiave stabile di un modello: i nomi si ripetono tra provider, la coppia no. */
export const modelKey = (provider: string, model: string): string => JSON.stringify([provider, model]);

export interface ModelSwap {
  /** Il modello oggi in memoria. */
  loaded: string;
  /** Quello che lo sostituirebbe. */
  chosen: string;
}

/**
 * Scegliere questo modello ne scarica un altro? Sì se il provider è locale, il modello non è né caricato né in caricamento
 * e un altro modello dello stesso provider è in memoria. Un modello cloud, uno già caricato o un provider senza modelli
 * caricati non chiedono nulla, e nemmeno un modello persistente: sta accanto agli altri.
 */
export function swapFor(providers: CatalogProvider[], ref: ModelRef | null): ModelSwap | null {
  if (!ref) return null;
  const provider = providers.find((p) => p.name === ref.provider);
  if (!provider || !hasVram(provider)) return null;
  const chosen = provider.models.find((m) => m.id === ref.model);
  if (!chosen || chosen.is_loaded || chosen.is_loading || chosen.is_persistent) return null;
  const loaded = mainLoadedModel(provider.models);
  return loaded ? { loaded: loaded.id, chosen: chosen.id } : null;
}

export function swapRequest({ loaded, chosen }: ModelSwap): ConfirmRequest {
  return {
    title: 'Caricare un altro modello?',
    message: `«${loaded}» è ora in memoria sulla GPU. Caricare «${chosen}» lo scarica: risposte o lavori in corso con quel modello potrebbero interrompersi, e il caricamento richiede da alcuni secondi a qualche minuto.`,
    confirmLabel: `Carica «${chosen}»`,
  };
}
