import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { FormattedMessage } from '../../api/chat';
import type { CatalogProvider } from '../../api/providers';
import type { CompactionNote, ThreadContext } from '../../api/threadContext';
import { jsonResponse, mockBackend } from '../../test/backend';
import { ThemeProvider } from '../../theme/ThemeContext';
import { Chat } from './Chat';

vi.mock('../tasks/TasksButton', () => ({ TasksButton: () => null }));
vi.mock('../projects/ProjectThreadLabel', () => ({ ProjectThreadLabel: () => null }));

const llama = (window: number | null): CatalogProvider => ({
  name: 'llamacpp',
  display_name: 'llama-swap',
  kind: 'openai_compat',
  cloud: false,
  clearance: 'private',
  healthy: true,
  models: [{ id: 'Qwen4-35B', is_vision: false, input_modalities: ['text'], is_loaded: true, context_window: window }],
});

const CATALOG = { providers: [llama(57_344)], default: { provider: 'llamacpp', model: 'Qwen4-35B' } };

const CONTEXT: ThreadContext = {
  thread_id: 't1',
  summary: { text: 'Il NAS ha IP 192.168.1.20.', covered: 24, updated_at: '2026-12-15T10:32:00Z', sensitivity: null },
  messages: 30,
  unsummarized: 6,
  keep: 4,
  autocompact: { enabled: true, threshold: 0.8 },
  compactions: [],
};

const reply = (id: string, used: number, window: number | null = 57_344): FormattedMessage => ({
  id,
  sender: 'assistant',
  content: 'ok',
  timestamp: '10:00',
  metrics: { context_usage: { window, used, parts: { recent: used / 2 } } },
});
const ask = (id: string): FormattedMessage => ({ id, sender: 'user', content: 'ciao', timestamp: '10:00' });

function setup(messages: FormattedMessage[], extra: { context?: ThreadContext; catalog?: unknown } = {}) {
  const backend = mockBackend({
    'GET /v1/models': () => jsonResponse(extra.catalog ?? CATALOG),
    'GET /v1/threads/t1/context': () => jsonResponse(extra.context ?? CONTEXT),
    'POST /v1/threads/t1/compact': () =>
      jsonResponse({ compacted: true, folded: 20, covered: 44, summary: 'nuovo', compaction: null, context: { ...CONTEXT, summary: { ...CONTEXT.summary!, covered: 44 } } }),
    'POST /v1/threads/t1/new-from-summary': () => jsonResponse({ thread_id: 'thread_99', title: 'Il NAS (dal riepilogo)' }),
  });
  const onSendMessage = vi.fn().mockResolvedValue(undefined);
  const onOpenNewThread = vi.fn();
  const view = (props: { messages: FormattedMessage[]; isLoading?: boolean }) => (
    <ThemeProvider>
      <Chat
        currentThreadId="t1"
        messages={props.messages}
        onSendMessage={onSendMessage}
        onOpenNewThread={onOpenNewThread}
        isLoading={props.isLoading ?? false}
        error={null}
        onClearError={() => {}}
      />
    </ThemeProvider>
  );
  const rendered = render(view({ messages }));
  return { ...backend, onSendMessage, onOpenNewThread, rerender: (props: Parameters<typeof view>[0]) => rendered.rerender(view(props)) };
}

const type = (text: string) => {
  const box = screen.getByRole('textbox', { name: 'Messaggio' });
  fireEvent.change(box, { target: { value: text } });
  fireEvent.keyDown(box, { key: 'Enter' });
};

beforeEach(() => {
  vi.spyOn(console, 'warn').mockImplementation(() => {});
  Element.prototype.scrollIntoView = vi.fn();
});
afterEach(cleanup);

describe('Chat: misuratore del contesto', () => {
  it("aprendo una conversazione parte dalle metriche della sua ultima risposta", async () => {
    setup([ask('u1'), reply('a1', 9_000), ask('u2'), reply('a2', 18_400)]);
    await waitFor(() => expect(screen.getByTestId('context-gauge-text').textContent).toBe('18k / 57k'));
  });

  it("si aggiorna quando arrivano le metriche del turno", async () => {
    const { rerender } = setup([ask('u1'), reply('a1', 9_000)]);
    await waitFor(() => expect(screen.getByTestId('context-gauge-text').textContent).toBe('9k / 57k'));
    rerender({ messages: [ask('u1'), reply('a1', 9_000), ask('u2'), { ...reply('ast_live', 52_000), content: '' }], isLoading: true });
    expect(screen.getByTestId('context-gauge-text').textContent).toBe('52k / 57k');
    expect(screen.getByTestId('context-gauge').getAttribute('data-level')).toBe('warning');
  });

  it('la finestra del modello scelto vince su quella dell\'ultimo turno (cambio modello)', async () => {
    setup([ask('u1'), reply('a1', 9_000, 8_192)]);
    await waitFor(() => expect(screen.getByTestId('context-gauge-text').textContent).toBe('9k / 57k'));
  });

  it("senza finestra né nel catalogo né nelle metriche mostra solo i token", async () => {
    setup([ask('u1'), reply('a1', 9_000, null)], { catalog: { providers: [llama(null)], default: { provider: 'llamacpp', model: 'Qwen4-35B' } } });
    await waitFor(() => expect(screen.getByTestId('context-gauge-text').textContent).toBe('9k'));
  });

  it("a fine turno rilegge il contesto: una compattazione automatica compare come nota in chat", async () => {
    const ctx = { ...CONTEXT, compactions: [{ id: 1, at: '2026-12-15T10:32:00Z', trigger: 'auto' as const, folded: 34, covered: 34, after_message_id: 'u2', summary: 'riassunto' }] };
    const { rerender } = setup([ask('u1'), reply('a1', 9_000), ask('u2')], { context: CONTEXT });
    mockBackend({
      'GET /v1/models': () => jsonResponse(CATALOG),
      'GET /v1/threads/t1/context': () => jsonResponse(ctx),
    });
    rerender({ messages: [ask('u1'), reply('a1', 9_000), ask('u2')], isLoading: true });
    expect(screen.queryByTestId('compaction-note')).toBeNull();
    rerender({ messages: [ask('u1'), reply('a1', 9_000), ask('u2'), reply('a2', 12_000)], isLoading: false });
    const note = await screen.findByTestId('compaction-note');
    expect(note.textContent).toContain('Conversazione riassunta: 34 messaggi');
  });
});

const NOTE: CompactionNote = { id: 1, at: '2026-12-15T10:40:00Z', trigger: 'manual', folded: 20, covered: 44, after_message_id: 'a1', summary: 'nuovo' };

describe('Chat: il misuratore dopo una compattazione a mano', () => {
  it('dopo /compact i numeri sono attenuati; il turno dopo li aggiorna', async () => {
    const backend = mockBackend({
      'GET /v1/models': () => jsonResponse(CATALOG),
      'GET /v1/threads/t1/context': () => jsonResponse(CONTEXT),
      'POST /v1/threads/t1/compact': () =>
        jsonResponse({ compacted: true, folded: 20, covered: 44, summary: 'nuovo', compaction: NOTE, context: { ...CONTEXT, compactions: [{ ...NOTE, after_message_id: 'msg_server_a1' }] } }),
    });
    void backend;
    const view = (messages: FormattedMessage[]) => (
      <ThemeProvider>
        <Chat currentThreadId="t1" messages={messages} onSendMessage={vi.fn()} isLoading={false} error={null} onClearError={() => {}} />
      </ThemeProvider>
    );
    // Nella chat aperta i messaggi hanno ancora gli id del client: la nota non li nomina
    const rendered = render(view([ask('u1'), reply('a1', 9_000)]));
    await waitFor(() => expect(screen.getByTestId('context-gauge').getAttribute('data-stale')).toBeNull());
    type('/compact');
    await waitFor(() => expect(screen.getByTestId('context-gauge').getAttribute('data-stale')).toBe('true'));
    rendered.rerender(view([ask('u1'), reply('a1', 9_000), ask('u2'), reply('a2', 4_000)]));
    await waitFor(() => expect(screen.getByTestId('context-gauge').getAttribute('data-stale')).toBeNull());
    expect(screen.getByTestId('context-gauge-text').textContent).toBe('4k / 57k');
  });

  it('riaprendo una conversazione compattata dopo la sua ultima risposta i numeri sono attenuati; una nota più vecchia no', async () => {
    setup([ask('u1'), reply('a1', 9_000)], { context: { ...CONTEXT, compactions: [NOTE] } });
    await waitFor(() => expect(screen.getByTestId('context-gauge').getAttribute('data-stale')).toBe('true'));
    cleanup();
    setup([ask('u1'), reply('a1', 9_000), ask('u2'), reply('a2', 5_000)], { context: { ...CONTEXT, compactions: [NOTE] } });
    await screen.findByTestId('compaction-note');
    // Le note arrivano dopo l'apertura: non sono una compattazione appena fatta
    await new Promise((r) => setTimeout(r, 50));
    expect(screen.getByTestId('context-gauge').getAttribute('data-stale')).toBeNull();
  });
});

describe('Chat: comando /compact', () => {
  it('non viene mandato come messaggio: compatta e avvisa', async () => {
    const { onSendMessage, requests } = setup([ask('u1'), reply('a1', 9_000)]);
    await waitFor(() => expect(screen.getByTestId('context-gauge-text')).toBeTruthy());
    type('/compact');
    await waitFor(() => expect(requests.some((r) => r.method === 'POST' && r.path === '/v1/threads/t1/compact')).toBe(true));
    expect(onSendMessage).not.toHaveBeenCalled();
    await screen.findByText('Conversazione compattata: 20 messaggi nel riepilogo.');
    expect((screen.getByRole('textbox', { name: 'Messaggio' }) as HTMLTextAreaElement).value).toBe('');
  });

  it('un testo che inizia con la barra ma non è il comando va al modello', async () => {
    const { onSendMessage, requests } = setup([ask('u1'), reply('a1', 9_000)]);
    await waitFor(() => expect(screen.getByTestId('context-gauge-text')).toBeTruthy());
    type('/etc/hosts cos\'è?');
    await waitFor(() => expect(onSendMessage).toHaveBeenCalledTimes(1));
    expect(requests.some((r) => r.path.endsWith('/compact'))).toBe(false);
  });

  it('/compact in incognito non parte e lo dice', async () => {
    const { onSendMessage, requests } = setup([ask('u1'), reply('a1', 9_000)]);
    fireEvent.click(screen.getByRole('button', { name: /Opzioni/ }));
    fireEvent.click(within(screen.getByRole('dialog', { name: "Opzioni dell'invio" })).getByRole('checkbox', { name: /Incognito/ }));
    fireEvent.keyDown(document, { key: 'Escape' });
    type('/compact');
    await screen.findByText('In incognito la conversazione non ha un riepilogo.');
    expect(onSendMessage).not.toHaveBeenCalled();
    expect(requests.some((r) => r.path.endsWith('/compact'))).toBe(false);
  });

  it('/help elenca i comandi senza mandare nulla', async () => {
    const { onSendMessage } = setup([ask('u1'), reply('a1', 9_000)]);
    type('/help');
    await screen.findByText(/Comandi: \/compact/);
    expect(onSendMessage).not.toHaveBeenCalled();
  });
});

describe('Chat: nuova chat dal riepilogo', () => {
  it('crea la conversazione e la fa aprire', async () => {
    const { onOpenNewThread } = setup([ask('u1'), reply('a1', 9_000)]);
    fireEvent.click(screen.getByTestId('context-gauge'));
    const panel = await screen.findByRole('dialog', { name: 'Contesto della conversazione' });
    await waitFor(() => expect((within(panel).getByRole('button', { name: 'Nuova chat dal riepilogo' }) as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(within(panel).getByRole('button', { name: 'Nuova chat dal riepilogo' }));
    await waitFor(() => expect(onOpenNewThread).toHaveBeenCalledWith('thread_99', 'Il NAS (dal riepilogo)'));
  });
});
