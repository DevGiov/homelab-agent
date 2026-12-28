import { describe, expect, it } from 'vitest';
import type { FormattedMessage } from '../api/chat';
import {
  applySnapshot,
  diagnosticsOf,
  extractMessageVersion,
  finalizeMessage,
  hasText,
  markApprovalResolved,
  markResolvedApprovals,
  mirrorToVersion,
  takeRequestPlace,
  waitLabel,
  webPrefetchFromEvent,
} from './chatMessages';

const assistant = (patch: Partial<FormattedMessage> = {}): FormattedMessage => ({
  id: 'a1',
  sender: 'assistant',
  content: '',
  timestamp: '10:00',
  ...patch,
});

describe('chatMessages', () => {
  it('finalizeMessage mantiene id e reasoning in streaming se la risposta finale non lo ha', () => {
    const final = finalizeMessage({ thread_id: 't', mode: 'ACT', response: '[Mode: act]\nFatto' }, 'a1', 'pensato');
    expect(final).toMatchObject({ id: 'a1', content: 'Fatto', mode: 'act', reasoning_content: 'pensato' });
    expect(finalizeMessage({ thread_id: 't', mode: 'chat', response: 'x', reasoning_content: 'dal backend' }, 'a1', 'stream').reasoning_content).toBe(
      'dal backend'
    );
  });

  it('applySnapshot sostituisce lo stato accumulato invece di accodarlo', () => {
    const msg = assistant({ content: 'vecchio', tool_used: 'tool_a' });
    expect(applySnapshot(msg, { content: 'stato completo', is_paused: true })).toMatchObject({
      content: 'stato completo',
      tool_used: 'tool_a',
    });
  });

  it('mirrorToVersion copia contenuto e reasoning nella versione in generazione', () => {
    const msg = assistant({
      content: 'nuovo',
      reasoning_content: 'r',
      versions: [{ id: 'v0', content: 'vecchio', timestamp: '' }, { id: 'v1', content: '', timestamp: '' }],
    });
    const mirrored = mirrorToVersion(msg, 1);
    expect(mirrored.versions?.map((v) => v.content)).toEqual(['vecchio', 'nuovo']);
    expect(msg.versions?.[1].content).toBe(''); // nessuna mutazione dell'originale
    expect(mirrorToVersion(msg, 5)).toBe(msg);
  });

  it('extractMessageVersion toglie i campi che non appartengono a una versione', () => {
    const version = extractMessageVersion(assistant({ content: 'x', versions: [], versionIndex: 0 }));
    expect(version).not.toHaveProperty('sender');
    expect(version).not.toHaveProperty('versions');
    expect(version).not.toHaveProperty('versionIndex');
    expect(version.content).toBe('x');
  });

  it('diagnosticsOf mappa i campi della risposta sul pannello diagnostica', () => {
    expect(diagnosticsOf({ tool_used: 't', mode: 'act', plan_steps: ['1'] })).toMatchObject({
      activeTool: 't',
      activeMode: 'act',
      activePlan: ['1'],
    });
    expect(diagnosticsOf(undefined)).toEqual({});
  });

  it('webPrefetchFromEvent segue avvio e completamento della ricerca web', () => {
    const started = webPrefetchFromEvent(undefined, 'web_prefetch.started', {}, 'domanda');
    expect(started).toEqual({ query: 'domanda', success: true, sources: [] });
    expect(webPrefetchFromEvent(started, 'web_prefetch.completed', { provider: 'ddg', latency_ms: 300 }, 'domanda')).toMatchObject({
      query: 'domanda',
      provider_used: 'ddg',
      latency_ms: 300,
    });
    expect(webPrefetchFromEvent(started, 'altro', {}, 'domanda')).toBe(started);
  });
});

describe('ricerca preventiva saltata per dati riservati', () => {
  it('diventa uno stato senza fonti con il motivo', async () => {
    const { webPrefetchFromEvent: fromEvent } = await import('./chatMessages');
    const res = fromEvent(undefined, 'web_prefetch.skipped', { reason: 'La conversazione contiene dati riservati', label: 'private' }, 'q');
    expect(res).toMatchObject({ success: false, error: 'sensitive', skipped_reason: 'La conversazione contiene dati riservati', label: 'private', sources: [] });
  });
});

describe('markApprovalResolved', () => {
  const msgs: FormattedMessage[] = [
    { id: 'a1', sender: 'assistant', content: 'x', timestamp: '10:00', request_id: 'apr_1', approval_required: true },
    { id: 'a2', sender: 'assistant', content: 'y', timestamp: '10:01', execution_trace: [{ tool_name: 't', request_id: 'apr_2', approval_required: true }] },
    { id: 'a3', sender: 'assistant', content: 'z', timestamp: '10:02' },
  ];

  it('segna la scheda nei campi del messaggio o nel passo della trace, con oggetti nuovi', () => {
    const out = markApprovalResolved(msgs, 'apr_2', 'approve');
    expect(out[1]).toMatchObject({ approval_resolved: true, approval_action: 'approve' });
    expect(out[0]).toBe(msgs[0]);
    expect(msgs[1].approval_resolved).toBeUndefined();
    expect(markApprovalResolved(msgs, 'apr_1', 'deny')[0]).toMatchObject({ approval_resolved: true, approval_action: 'deny' });
  });
});

describe('applySnapshot — testo scartato', () => {
  it('uno snapshot con testo vuoto (dopo un content_reset) vale più del testo locale', () => {
    const msg: FormattedMessage = { id: 'a', sender: 'assistant', content: 'vecchio', reasoning_content: 'r', timestamp: '10:00' };
    expect(applySnapshot(msg, { content: '', reasoning_content: 'r' }).content).toBe('');
    expect(applySnapshot(msg, {}).content).toBe('vecchio');
  });
});

describe('waitLabel e hasText', () => {
  const base: FormattedMessage = { id: 'a', sender: 'assistant', content: '', timestamp: '10:00' };
  it('la riconnessione prevale, poi il tool in corso', () => {
    expect(waitLabel({ ...base, reconnecting: true, liveStep: { tool: 'x' } })).toBe('Riconnessione…');
    expect(waitLabel({ ...base, liveStep: { tool: 'web_search' } })).toBe('In esecuzione: web_search…');
    expect(waitLabel(base)).toBeNull();
  });
  it('il testo di soli spazi non è testo', () => {
    expect(hasText('  \n ')).toBe(false);
    expect(hasText(undefined)).toBe(false);
    expect(hasText(' a ')).toBe(true);
  });
});

describe('approvazioni: la risposta al posto della richiesta', () => {
  const msg = (id: string, extra: Partial<FormattedMessage> = {}): FormattedMessage => ({ id, sender: 'assistant', content: id, timestamp: '10:00', ...extra });
  const ids = (messages: FormattedMessage[]) => messages.map((m) => [m.id, m.content]);

  it('la richiesta con quell\'id esce e la risposta ne prende il posto e l\'id', () => {
    const after = takeRequestPlace([msg('m1', { approval_required: true, request_id: 'apr_1' }), msg('res', { replaces_message_id: 'm1' })], 'apr_1');
    expect(ids(after)).toEqual([['m1', 'res']]);
    expect(after[0].replaces_message_id).toBeUndefined();
  });

  it('arrivata in streaming con un id suo, si riconosce dal request_id; un\'altra richiesta resta', () => {
    const other = msg('m0', { approval_required: true, request_id: 'apr_0' });
    const local = msg('ast_9', { approval_required: true, request_id: 'apr_1' });
    expect(ids(takeRequestPlace([other, local, msg('res', { replaces_message_id: 'm1' })], 'apr_1'))).toEqual([['m0', 'm0'], ['m1', 'res']]);
  });

  it('senza replaces_message_id non cambia niente', () => {
    const messages = [msg('m1', { approval_required: true, request_id: 'apr_1' }), msg('res')];
    expect(takeRequestPlace(messages, 'apr_1')).toBe(messages);
  });

  it('con lo stato del server la posizione non dice niente', () => {
    const state = { request_id: 'apr_1', status: 'pending' as const, question: 'Scarico?' };
    const [first] = markResolvedApprovals([msg('m1', { approval_required: true, approval_state: state }), msg('m2')]);
    expect(first.approval_resolved).toBeUndefined();
  });
});
