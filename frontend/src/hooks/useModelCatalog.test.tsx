import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { CatalogProvider } from '../api/providers';
import { jsonResponse, mockBackend } from '../test/backend';
import { swapFor } from '../utils/modelSwap';
import { notifyModelCatalogChanged, startModelOf, useModelCatalog } from './useModelCatalog';

const local = (loaded: string | null, extra: Partial<CatalogProvider> = {}): CatalogProvider => ({
  name: 'llamacpp',
  display_name: 'llama-swap',
  kind: 'openai_compat',
  cloud: false,
  clearance: 'private',
  healthy: true,
  models: ['Strata-35B', 'PXQN-27B'].map((id) => ({ id, is_vision: false, input_modalities: ['text'], is_loaded: id === loaded })),
  ...extra,
});

const cloud: CatalogProvider = {
  name: 'bedrock',
  display_name: 'AWS Bedrock',
  kind: 'bedrock',
  cloud: true,
  clearance: 'internal',
  healthy: true,
  models: [{ id: 'claude-sonnet', is_vision: true, input_modalities: ['text'], is_loaded: true }],
};

const PXQN = { provider: 'llamacpp', model: 'PXQN-27B' };

beforeEach(() => vi.spyOn(console, 'warn').mockImplementation(() => {}));
afterEach(cleanup);

describe('startModelOf: da dove parte una conversazione nuova', () => {
  it('se il provider predefinito è locale e un suo modello è caricato, quello', () => {
    expect(startModelOf([local('Strata-35B')], PXQN)).toEqual({ provider: 'llamacpp', model: 'Strata-35B' });
  });

  it('se nessun modello è caricato, il predefinito', () => {
    expect(startModelOf([local(null)], PXQN)).toEqual(PXQN);
  });

  it('con il predefinito cloud, il predefinito: un modello cloud non è mai "caricato"', () => {
    const def = { provider: 'bedrock', model: 'claude-sonnet' };
    expect(startModelOf([local('Strata-35B'), cloud], def)).toEqual(def);
  });

  it('un motore locale che non è llama.cpp (Ollama) non ha un modello "caricato" da seguire', () => {
    expect(startModelOf([local('Strata-35B', { kind: 'ollama' })], PXQN)).toEqual(PXQN);
  });

  it('segue solo il provider predefinito: il caricato di un altro provider non conta', () => {
    const other = { ...local('Strata-35B'), name: 'altro' };
    expect(startModelOf([other, local(null)], PXQN)).toEqual(PXQN);
  });

  it('un modello persistente (seconda GPU) non è "il caricato", nemmeno se viene prima nella lista', () => {
    const small = { id: 'Aux-2B', is_vision: false, input_modalities: ['text'], is_loaded: true, is_persistent: true };
    const withSmall = (loaded: string | null) => { const p = local(loaded); return { ...p, models: [small, ...p.models] }; };
    expect(startModelOf([withSmall('Strata-35B')], PXQN)).toEqual({ provider: 'llamacpp', model: 'Strata-35B' });
    expect(startModelOf([withSmall(null)], PXQN)).toEqual(PXQN);
    // Non scarica e non viene scaricato: nessuna conferma di cambio modello
    expect(swapFor([withSmall(null)], PXQN)).toBeNull();
    expect(swapFor([withSmall('Strata-35B')], PXQN)).toEqual({ loaded: 'Strata-35B', chosen: 'PXQN-27B' });
    const idleSmall = { ...local('Strata-35B'), models: [{ ...small, is_loaded: false }, ...local('Strata-35B').models] };
    expect(swapFor([idleSmall], { provider: 'llamacpp', model: 'Aux-2B' })).toBeNull();
  });

  it('senza catalogo non c\'è nulla', () => {
    expect(startModelOf([], null)).toBeNull();
  });
});

describe('useModelCatalog', () => {
  it('espone startModel (il caricato) e lascia defaultModel quello del backend', async () => {
    mockBackend({ 'GET /v1/models': () => jsonResponse({ providers: [local('Strata-35B'), cloud], default: PXQN }) });
    const { result } = renderHook(() => useModelCatalog());
    await waitFor(() => expect(result.current.providers).toHaveLength(2));
    expect(result.current.startModel).toEqual({ provider: 'llamacpp', model: 'Strata-35B' });
    expect(result.current.defaultModel).toEqual(PXQN);
    expect(result.current.loadedModel).toBe('Strata-35B');
  });

  it('prima che arrivi il catalogo non c\'è una partenza', () => {
    mockBackend({ 'GET /v1/models': () => new Promise<Response>(() => {}) as unknown as Response });
    const { result } = renderHook(() => useModelCatalog());
    expect(result.current.startModel).toBeNull();
  });

  it('la partenza segue il modello caricato quando il catalogo si aggiorna', async () => {
    let loaded = 'Strata-35B';
    mockBackend({ 'GET /v1/models': () => jsonResponse({ providers: [local(loaded)], default: PXQN }) });
    const { result } = renderHook(() => useModelCatalog());
    await waitFor(() => expect(result.current.startModel?.model).toBe('Strata-35B'));
    loaded = 'PXQN-27B';
    await act(() => result.current.refreshModels());
    expect(result.current.startModel?.model).toBe('PXQN-27B');
  });

  it('rilegge il catalogo quando le impostazioni cambiano (notifyModelCatalogChanged)', async () => {
    const { requests } = mockBackend({ 'GET /v1/models': () => jsonResponse({ providers: [local(null)], default: PXQN }) });
    renderHook(() => useModelCatalog());
    await waitFor(() => expect(requests).toHaveLength(1));
    act(() => notifyModelCatalogChanged());
    await waitFor(() => expect(requests).toHaveLength(2));
  });

  it('smette di ascoltare quando il componente sparisce', async () => {
    const { requests } = mockBackend({ 'GET /v1/models': () => jsonResponse({ providers: [], default: null }) });
    const { unmount } = renderHook(() => useModelCatalog());
    await waitFor(() => expect(requests).toHaveLength(1));
    unmount();
    notifyModelCatalogChanged();
    await Promise.resolve();
    expect(requests).toHaveLength(1);
  });
});
