import { useCallback, useEffect, useMemo, useState } from 'react';
import { getModelCatalog, type CatalogProvider, type ModelCatalogResponse, type ModelDetail, type ModelRef } from '../api/providers';
import { hasVram, mainLoadedModel } from '../utils/modelSwap';

const VISION_NAME = /qwen3\.6|vl|vision|llava|pixtral|gemma-4/i;

const NO_DETAILS: ModelDetail[] = [];

/** Chi tiene un catalogo ascolta questo evento: lo manda `notifyModelCatalogChanged`. */
const CATALOG_CHANGED = 'homelab:model-catalog-changed';

/** Le impostazioni (provider, modello predefinito) sono cambiate: i cataloghi aperti si rileggono. */
export function notifyModelCatalogChanged() {
  window.dispatchEvent(new Event(CATALOG_CHANGED));
}

/** Chiama `listener` quando le impostazioni sono cambiate; ritorna come smettere. */
export function onModelCatalogChanged(listener: () => void): () => void {
  window.addEventListener(CATALOG_CHANGED, listener);
  return () => window.removeEventListener(CATALOG_CHANGED, listener);
}

/**
 * Da dove parte una conversazione nuova: se il provider predefinito è locale e uno dei suoi modelli è in memoria, quello
 * (inviare con un altro lo scaricherebbe); altrimenti il predefinito del catalogo. Il predefinito del backend (`default`)
 * resta quello dei lavori in background.
 */
export function startModelOf(providers: CatalogProvider[], defaultModel: ModelRef | null): ModelRef | null {
  const provider = providers.find((p) => p.name === defaultModel?.provider);
  if (!provider || !hasVram(provider)) return defaultModel;
  const loaded = mainLoadedModel(provider.models);
  return loaded ? { provider: provider.name, model: loaded.id } : defaultModel;
}

/**
 * Catalogo dei modelli per i selettori: i provider attivi, ognuno con i suoi modelli, e la scelta di partenza (`startModel`,
 * la coppia provider e modello di una conversazione nuova). `defaultModel` è il predefinito del backend; `modelDetails` e
 * `loadedModel` sono quelli del provider predefinito, per i lavori in background che non scelgono un provider.
 */
export function useModelCatalog() {
  const [catalog, setCatalog] = useState<ModelCatalogResponse | null>(null);

  const refreshModels = useCallback(async () => {
    try {
      setCatalog(await getModelCatalog());
    } catch (err) {
      console.warn('Modelli della chat non caricati:', err);
    }
  }, []);

  useEffect(() => {
    refreshModels();
    return onModelCatalogChanged(() => void refreshModels());
  }, [refreshModels]);

  const providers: CatalogProvider[] = catalog?.providers ?? [];
  const defaultModel: ModelRef | null = catalog?.default ?? null;
  const startModel = useMemo(() => startModelOf(catalog?.providers ?? [], catalog?.default ?? null), [catalog]);
  const modelDetails = providers.find((p) => p.name === defaultModel?.provider)?.models ?? NO_DETAILS;

  const isVisionModel = (ref: ModelRef) =>
    providers.find((p) => p.name === ref.provider)?.models.find((m) => m.id === ref.model)?.is_vision ?? VISION_NAME.test(ref.model);

  const loadedModel = mainLoadedModel(modelDetails)?.id ?? null;

  /** La finestra di contesto che il provider dichiara per il modello (W23); null se non la dichiara. */
  const contextWindowOf = (ref: ModelRef | null): number | null =>
    (ref && providers.find((p) => p.name === ref.provider)?.models.find((m) => m.id === ref.model)?.context_window) || null;

  return { providers, defaultModel, startModel, modelDetails, loadedModel, refreshModels, isVisionModel, contextWindowOf };
}

export type ModelCatalog = ReturnType<typeof useModelCatalog>;
