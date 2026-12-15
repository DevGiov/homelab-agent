import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ContextUsage } from '../../api/chat';
import type { ThreadContext } from '../../api/threadContext';
import { ConfirmDialog } from '../ConfirmDialog';
import { useConfirm } from '../../hooks/useConfirm';
import { useFeedback } from '../../hooks/useFeedback';
import { useThreadContext } from '../../hooks/useThreadContext';
import { jsonResponse, mockBackend } from '../../test/backend';
import { ContextGauge } from './ContextGauge';

const USAGE: ContextUsage = {
  window: 57_344,
  used: 18_400,
  parts: { system_tools: 6000, profile: 300, summary: 900, recent: 7000, memory: 1200, tool_results: 2500, request: 500 },
  history: { in_prompt: 10, unsummarized: 10, autocompact: true },
};

const CONTEXT: ThreadContext = {
  thread_id: 't1',
  summary: { text: 'Il NAS ha IP 192.168.1.20.', covered: 24, updated_at: '2026-12-15T10:32:00Z', sensitivity: 'private' },
  messages: 30,
  unsummarized: 6,
  keep: 4,
  autocompact: { enabled: true, threshold: 0.8 },
  compactions: [],
};

const NO_SUMMARY: ThreadContext = { ...CONTEXT, summary: null, unsummarized: 30 };

interface Props {
  usage?: ContextUsage | null;
  modelWindow?: number | null;
  incognito?: boolean;
  turnRunning?: boolean;
  threadId?: string | null;
  onNewChat?: () => void;
  stale?: boolean;
}

/** Il misuratore con il suo hook e il dialogo di conferma, come li monta la chat. */
function Harness({ usage = USAGE, modelWindow = null, incognito = false, turnRunning = false, threadId = 't1', onNewChat = () => {}, stale = false }: Props) {
  const { notify, feedback } = useFeedback();
  const thread = useThreadContext(threadId, { isLoading: turnRunning, incognito, notify });
  const { confirm, dialog } = useConfirm();
  return (
    <>
      <ContextGauge usage={usage} modelWindow={modelWindow} threadId={threadId} thread={thread} incognito={incognito} turnRunning={turnRunning} onNewChat={onNewChat} confirm={confirm} stale={stale} />
      <ConfirmDialog {...dialog} />
      {feedback && <p data-testid="toast">{feedback.text}</p>}
    </>
  );
}

const gauge = () => screen.getByTestId('context-gauge');
const open = async () => {
  fireEvent.click(gauge());
  return screen.findByRole('dialog', { name: 'Contesto della conversazione' });
};

afterEach(cleanup);

describe('misuratore: numeri e colori', () => {
  it('mostra "usati / finestra" con l\'etichetta accessibile coi numeri', () => {
    mockBackend({ 'GET /v1/threads/t1/context': () => jsonResponse(CONTEXT) });
    render(<Harness />);
    expect(screen.getByTestId('context-gauge-text').textContent).toBe('18k / 57k');
    expect(gauge().getAttribute('aria-label')).toBe('Contesto: 18k token su 57k, 32% della finestra');
    expect(gauge().getAttribute('data-level')).toBe('normal');
  });

  it('senza finestra mostra solo i token usati e lo dice', async () => {
    mockBackend({ 'GET /v1/threads/t1/context': () => jsonResponse(CONTEXT) });
    render(<Harness usage={{ ...USAGE, window: null }} />);
    expect(screen.getByTestId('context-gauge-text').textContent).toBe('18k');
    expect(gauge().getAttribute('aria-label')).toBe('Contesto: 18k token; finestra del modello sconosciuta');
    const panel = await open();
    expect(panel.textContent).toContain('non dichiara la finestra');
  });

  it('la finestra del modello scelto per il prossimo messaggio vince su quella dell\'ultimo turno', () => {
    mockBackend({ 'GET /v1/threads/t1/context': () => jsonResponse(CONTEXT) });
    render(<Harness modelWindow={200_000} />);
    expect(screen.getByTestId('context-gauge-text').textContent).toBe('18k / 200k');
  });

  it.each([
    [7_900, 'normal'],
    [8_000, 'warning'],
    [9_499, 'warning'],
    [9_500, 'critical'],
  ])('con %i token su 10000 il misuratore è %s', (used, level) => {
    mockBackend({ 'GET /v1/threads/t1/context': () => jsonResponse(CONTEXT) });
    render(<Harness usage={{ window: 10_000, used, parts: {} }} />);
    expect(gauge().getAttribute('data-level')).toBe(level);
    expect(gauge().className).toContain({ normal: 'text-accent-text', warning: 'text-amber-400', critical: 'text-rose-400' }[level]);
  });

  it('una conversazione senza metriche ma col modello noto parte da zero; senza niente di noto non mostra numeri', () => {
    mockBackend({ 'GET /v1/threads/t1/context': () => jsonResponse(CONTEXT) });
    const { unmount } = render(<Harness usage={null} modelWindow={57_344} />);
    expect(screen.getByTestId('context-gauge-text').textContent).toBe('0 / 57k');
    unmount();
    render(<Harness usage={null} />);
    expect(screen.getByTestId('context-gauge-text').textContent).toBe('—');
  });

  it('una conversazione nuova senza nulla di noto non ha il misuratore', () => {
    mockBackend({});
    render(<Harness usage={null} threadId={null} />);
    expect(screen.queryByTestId('context-gauge')).toBeNull();
  });
});

describe('pannello', () => {
  it('ha i blocchi del prompt nell\'ordine del prompt e lo stato del riepilogo', async () => {
    mockBackend({ 'GET /v1/threads/t1/context': () => jsonResponse(CONTEXT) });
    render(<Harness />);
    const panel = await open();
    expect(within(panel).getByTestId('context-panel-total').textContent).toContain('18k / 57k (32%)');
    const keys = within(panel).getAllByTestId(/^context-part-/).map((el) => el.getAttribute('data-testid'));
    expect(keys).toEqual(['system_tools', 'profile', 'summary', 'recent', 'memory', 'tool_results', 'request'].map((k) => `context-part-${k}`));
    expect(within(panel).getByTestId('context-part-recent').textContent).toContain('7k');
    await waitFor(() => expect(within(panel).getByTestId('context-summary-status').textContent).toContain('copre 24 messaggi'));
    expect(within(panel).getByTestId('context-summary-status').textContent).toMatch(/aggiornato alle \d{1,2}[:.]\d{2}/);
  });

  it('senza riepilogo lo dice e i comandi che ne hanno bisogno sono spenti', async () => {
    mockBackend({ 'GET /v1/threads/t1/context': () => jsonResponse(NO_SUMMARY) });
    render(<Harness />);
    const panel = await open();
    await waitFor(() => expect(within(panel).getByTestId('context-summary-status').textContent).toContain('Nessun riepilogo'));
    expect((within(panel).getByRole('button', { name: 'Riepilogo' }) as HTMLButtonElement).disabled).toBe(true);
    expect((within(panel).getByRole('button', { name: 'Nuova chat dal riepilogo' }) as HTMLButtonElement).disabled).toBe(true);
    expect((within(panel).getByRole('button', { name: 'Compatta ora' }) as HTMLButtonElement).disabled).toBe(false);
  });

  it('con la compattazione spenta dice che i messaggi più vecchi non sono nel prompt', async () => {
    mockBackend({ 'GET /v1/threads/t1/context': () => jsonResponse(CONTEXT) });
    render(<Harness usage={{ ...USAGE, history: { in_prompt: 6, unsummarized: 14, autocompact: false } }} />);
    const panel = await open();
    expect(within(panel).getByRole('note').textContent).toContain('8 messaggi più vecchi non sono nel prompt');
  });

  it('con la compattazione accesa e tutto nel prompt non avvisa', async () => {
    mockBackend({ 'GET /v1/threads/t1/context': () => jsonResponse(CONTEXT) });
    render(<Harness />);
    const panel = await open();
    expect(within(panel).queryByRole('note')).toBeNull();
  });

  it('si chiude con Esc e con un clic fuori', async () => {
    mockBackend({ 'GET /v1/threads/t1/context': () => jsonResponse(CONTEXT) });
    render(<Harness />);
    await open();
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).toBeNull();
    await open();
    fireEvent.mouseDown(document.body);
    expect(screen.queryByRole('dialog')).toBeNull();
  });
});

describe('azioni', () => {
  it('«Compatta ora» chiama il backend e mostra la conferma', async () => {
    const compacted: ThreadContext = { ...CONTEXT, unsummarized: 4, summary: { ...CONTEXT.summary!, covered: 26 } };
    const { requests } = mockBackend({
      'GET /v1/threads/t1/context': () => jsonResponse(CONTEXT),
      'POST /v1/threads/t1/compact': () =>
        jsonResponse({ compacted: true, folded: 2, covered: 26, summary: 'nuovo', compaction: null, context: compacted }),
    });
    render(<Harness />);
    const panel = await open();
    fireEvent.click(within(panel).getByRole('button', { name: 'Compatta ora' }));
    await waitFor(() => expect(screen.getByTestId('toast').textContent).toContain('Conversazione compattata: 2 messaggi'));
    expect(requests.some((r) => r.method === 'POST' && r.path === '/v1/threads/t1/compact')).toBe(true);
    await waitFor(() => expect(within(panel).getByTestId('context-summary-status').textContent).toContain('copre 26 messaggi'));
  });

  it('«Compatta ora» non è disponibile mentre un turno lavora', async () => {
    mockBackend({ 'GET /v1/threads/t1/context': () => jsonResponse(CONTEXT) });
    render(<Harness turnRunning />);
    const panel = await open();
    expect((within(panel).getByRole('button', { name: 'Compatta ora' }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("un errore del backend si mostra com'è", async () => {
    mockBackend({
      'GET /v1/threads/t1/context': () => jsonResponse(CONTEXT),
      'POST /v1/threads/t1/compact': () => jsonResponse({ detail: { code: 'summary_failed', message: 'Il modello non ha risposto.' } }, 502),
    });
    render(<Harness />);
    const panel = await open();
    fireEvent.click(within(panel).getByRole('button', { name: 'Compatta ora' }));
    await waitFor(() => expect(screen.getByTestId('toast').textContent).toBe('Il modello non ha risposto.'));
  });

  it('in incognito le azioni sono spente, nessuna richiesta parte e il pannello lo dice', async () => {
    const { requests } = mockBackend({});
    render(<Harness incognito />);
    const panel = await open();
    for (const name of ['Compatta ora', 'Riepilogo', 'Nuova chat dal riepilogo']) {
      expect((within(panel).getByRole('button', { name }) as HTMLButtonElement).disabled).toBe(true);
    }
    expect(panel.textContent).toContain('In incognito la conversazione non ha un riepilogo');
    expect(requests).toEqual([]); // nemmeno la lettura dello stato
  });

  it('«Riepilogo» mostra il testo, lo salva modificato senza cambiare altro', async () => {
    const edited: ThreadContext = { ...CONTEXT, summary: { ...CONTEXT.summary!, text: 'Il NAS ha IP 192.168.1.21.' } };
    const { requests } = mockBackend({
      'GET /v1/threads/t1/context': () => jsonResponse(CONTEXT),
      'PUT /v1/threads/t1/summary': () => jsonResponse(edited),
    });
    render(<Harness />);
    const panel = await open();
    await waitFor(() => expect((within(panel).getByRole('button', { name: 'Riepilogo' }) as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(within(panel).getByRole('button', { name: 'Riepilogo' }));
    const text = within(panel).getByRole('textbox', { name: 'Testo del riepilogo' }) as HTMLTextAreaElement;
    expect(text.value).toBe('Il NAS ha IP 192.168.1.20.');
    expect(panel.textContent).toContain('Dati privati'); // l'etichetta salvata, sola lettura
    const save = within(panel).getByRole('button', { name: 'Salva' }) as HTMLButtonElement;
    expect(save.disabled).toBe(true);
    fireEvent.change(text, { target: { value: 'Il NAS ha IP 192.168.1.21.' } });
    fireEvent.click(save);
    await waitFor(() => expect(screen.getByTestId('toast').textContent).toBe('Riepilogo salvato.'));
    expect(requests.find((r) => r.method === 'PUT')?.body).toEqual({ summary: 'Il NAS ha IP 192.168.1.21.' });
    expect(within(panel).getByTestId('context-summary-status')).toBeTruthy(); // torna alla vista principale
  });

  it('«Azzera» chiede conferma; confermando toglie il riepilogo', async () => {
    const { requests } = mockBackend({
      'GET /v1/threads/t1/context': () => jsonResponse(CONTEXT),
      'DELETE /v1/threads/t1/summary': () => jsonResponse({ ...NO_SUMMARY }),
    });
    render(<Harness />);
    const panel = await open();
    await waitFor(() => expect((within(panel).getByRole('button', { name: 'Riepilogo' }) as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(within(panel).getByRole('button', { name: 'Riepilogo' }));
    fireEvent.click(within(panel).getByRole('button', { name: 'Azzera' }));
    const confirm = await screen.findByRole('alertdialog');
    expect(requests.some((r) => r.method === 'DELETE')).toBe(false);
    // Il clic nel dialogo non chiude il pannello sotto
    fireEvent.mouseDown(within(confirm).getByRole('button', { name: 'Azzera' }));
    expect(screen.getByRole('dialog', { name: 'Contesto della conversazione' })).toBeTruthy();
    fireEvent.click(within(confirm).getByRole('button', { name: 'Azzera' }));
    await waitFor(() => expect(requests.some((r) => r.method === 'DELETE' && r.path === '/v1/threads/t1/summary')).toBe(true));
    await waitFor(() => expect(within(panel).getByTestId('context-summary-status').textContent).toContain('Nessun riepilogo'));
  });

  it('«Azzera» annullato non cambia nulla', async () => {
    const { requests } = mockBackend({ 'GET /v1/threads/t1/context': () => jsonResponse(CONTEXT) });
    render(<Harness />);
    const panel = await open();
    await waitFor(() => expect((within(panel).getByRole('button', { name: 'Riepilogo' }) as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(within(panel).getByRole('button', { name: 'Riepilogo' }));
    fireEvent.click(within(panel).getByRole('button', { name: 'Azzera' }));
    fireEvent.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Annulla' }));
    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull());
    expect(requests.some((r) => r.method === 'DELETE')).toBe(false);
  });

  it('«Nuova chat dal riepilogo» crea la conversazione e la passa a chi la apre', async () => {
    const onNewChat = vi.fn();
    mockBackend({ 'GET /v1/threads/t1/context': () => jsonResponse(CONTEXT) });
    render(<Harness onNewChat={onNewChat} />);
    const panel = await open();
    await waitFor(() => expect((within(panel).getByRole('button', { name: 'Nuova chat dal riepilogo' }) as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(within(panel).getByRole('button', { name: 'Nuova chat dal riepilogo' }));
    expect(onNewChat).toHaveBeenCalledTimes(1);
  });
});

describe('misuratore: soglia e numeri dopo una compattazione', () => {
  it('segna la soglia della compattazione automatica sulla barra e la scrive', async () => {
    mockBackend({ 'GET /v1/threads/t1/context': () => jsonResponse(CONTEXT) });
    render(<Harness />);
    const panel = await open();
    const tick = await within(panel).findByTestId('context-threshold');
    expect(tick.style.left).toBe('80%');
    expect(within(panel).getByTestId('context-autocompact').textContent).toContain("all'80%");
  });

  it('una soglia del 70% si scrive "al 70%"', async () => {
    mockBackend({ 'GET /v1/threads/t1/context': () => jsonResponse({ ...CONTEXT, autocompact: { enabled: true, threshold: 0.7 } }) });
    render(<Harness />);
    const panel = await open();
    expect((await within(panel).findByTestId('context-autocompact')).textContent).toContain('al 70%');
  });

  it('con la compattazione automatica spenta non c\'è la tacca e lo dice', async () => {
    mockBackend({ 'GET /v1/threads/t1/context': () => jsonResponse({ ...CONTEXT, autocompact: { enabled: false, threshold: 0.8 } }) });
    render(<Harness />);
    const panel = await open();
    expect((await within(panel).findByTestId('context-autocompact')).textContent).toContain('spenta');
    expect(within(panel).queryByTestId('context-threshold')).toBeNull();
  });

  it('dopo una compattazione a mano i numeri sono attenuati e il pannello dice che si aggiornano al prossimo messaggio', async () => {
    mockBackend({ 'GET /v1/threads/t1/context': () => jsonResponse(CONTEXT) });
    render(<Harness stale />);
    expect(gauge().getAttribute('data-stale')).toBe('true');
    expect(gauge().getAttribute('aria-label')).toContain('si aggiornano al prossimo messaggio');
    const panel = await open();
    expect(within(panel).getByTestId('context-stale').textContent).toContain('appena compattata');
  });
});

