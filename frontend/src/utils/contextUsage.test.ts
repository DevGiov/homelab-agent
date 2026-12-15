import { describe, expect, it } from 'vitest';
import type { FormattedMessage } from '../api/chat';
import { clockOf, contextLevel, contextShare, formatTokens, gaugeAriaLabel, gaugeText, partsOf, usageBeforeCompaction, usageOf } from './contextUsage';

describe('formatTokens', () => {
  it.each([
    [0, '0'],
    [850, '850'],
    [1500, '1,5k'],
    [9999, '10k'],
    [18_400, '18k'],
    [57_344, '57k'],
    [200_000, '200k'],
    [1_200_000, '1,2M'],
  ])('%i -> %s', (tokens, text) => expect(formatTokens(tokens)).toBe(text));
});

describe('misuratore', () => {
  it('mostra "usati / finestra", e solo "usati" senza finestra', () => {
    expect(gaugeText(18_400, 57_344)).toBe('18k / 57k');
    expect(gaugeText(18_400, null)).toBe('18k');
    expect(gaugeText(18_400, undefined)).toBe('18k');
  });

  it('i colori cambiano a 80% (avviso) e a 95% (critico); senza finestra è sempre normale', () => {
    const level = (used: number) => contextLevel(contextShare(used, 1000));
    expect(level(790)).toBe('normal');
    expect(level(800)).toBe('warning');
    expect(level(949)).toBe('warning');
    expect(level(950)).toBe('critical');
    expect(level(1200)).toBe('critical');
    expect(contextLevel(contextShare(900_000, null))).toBe('normal');
    expect(contextShare(5, 0)).toBeNull();
  });

  it("l'etichetta per i lettori di schermo ha i numeri", () => {
    expect(gaugeAriaLabel(18_400, 57_344)).toBe('Contesto: 18k token su 57k, 32% della finestra');
    expect(gaugeAriaLabel(18_400, null)).toBe('Contesto: 18k token; finestra del modello sconosciuta');
  });
});

const assistant = (id: string, metrics?: FormattedMessage['metrics']): FormattedMessage => ({ id, sender: 'assistant', content: 'x', timestamp: '', metrics });
const usage = { window: 57_344, used: 1000, parts: { summary: 100 } };

describe('usageOf', () => {
  it("prende l'uso dell'ultima risposta che ce l'ha", () => {
    const messages = [assistant('a', { context_usage: { ...usage, used: 500 } }), { id: 'u', sender: 'user', content: 'ciao', timestamp: '' } as FormattedMessage, assistant('b', { context_usage: usage }), assistant('c', {})];
    expect(usageOf(messages)?.used).toBe(1000);
  });

  it('una conversazione senza metriche non ha un uso', () => {
    expect(usageOf([assistant('a')])).toBeNull();
    expect(usageOf([])).toBeNull();
  });
});

describe('partsOf', () => {
  it("dà i blocchi noti nell'ordine del prompt, senza quelli a zero", () => {
    const parts = partsOf({ window: null, used: 900, parts: { request: 10, recent: 300, system_tools: 400, summary: 0, tool_results: 190 } });
    expect(parts.map((p) => [p.key, p.tokens])).toEqual([
      ['system_tools', 400],
      ['recent', 300],
      ['tool_results', 190],
      ['request', 10],
    ]);
    expect(parts[0].label).toBe('Istruzioni e tool');
  });
});

describe('clockOf', () => {
  it("dà l'ora o niente", () => {
    expect(clockOf('2026-12-15T10:32:00Z')).toMatch(/\d{1,2}[:.]\d{2}/);
    expect(clockOf('boh')).toBe('');
    expect(clockOf(null)).toBe('');
  });
});

describe('usageBeforeCompaction', () => {
  const manual = { trigger: 'manual', after_message_id: 'msg_9' };
  it('una compattazione a mano subito dopo l\'ultimo messaggio salvato rende vecchi i numeri', () => {
    expect(usageBeforeCompaction(manual, 'msg_9', null, 10)).toBe(true);
  });
  it('nella chat aperta: la nota è comparsa e i messaggi sono ancora quelli di allora', () => {
    expect(usageBeforeCompaction(manual, 'client-42', 10, 10)).toBe(true);
    expect(usageBeforeCompaction(manual, 'client-44', 10, 12)).toBe(false);
  });
  it('dopo un messaggio nuovo, o per una compattazione automatica, i numeri valgono', () => {
    expect(usageBeforeCompaction(manual, 'msg_11', null, 12)).toBe(false);
    expect(usageBeforeCompaction({ trigger: 'auto', after_message_id: 'msg_9' }, 'msg_9', 10, 10)).toBe(false);
    expect(usageBeforeCompaction(undefined, 'msg_9', 10, 10)).toBe(false);
  });
});
