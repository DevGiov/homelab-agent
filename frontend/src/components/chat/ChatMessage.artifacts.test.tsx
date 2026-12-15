import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { FormattedMessage } from '../../api/chat';
import { jsonResponse, mockBackend } from '../../test/backend';
import { ChatMessage } from './ChatMessage';

const models = { defaultModel: null } as never;
const GAME = '<!doctype html><html><head><title>Neon</title></head><body><canvas></canvas><script>1</script></body></html>';

const meta = {
  artifact_id: 'art_game',
  name: 'NEON DRIFT',
  title: 'NEON DRIFT',
  type: 'game',
  mime_type: 'text/html',
  storage_uri: '/data/artifacts/art_game_neon-drift.html',
  run_id: 'manual_or_direct',
  created_at: '2026-12-15T10:00:00Z',
  size: 12 * 1024 + 410,
  source: 'chat',
  thread_id: 't1',
  task_id: null,
};

const message = (extra: Partial<FormattedMessage> = {}): FormattedMessage => ({
  id: 'a1',
  sender: 'assistant',
  timestamp: '10:00',
  content: 'Ecco il gioco, lo vedi qui sotto.',
  execution_trace: [
    { step_id: 1, tool_name: 'save_artifact', args: { title: 'NEON DRIFT' }, result: { artifact_id: 'art_game', title: 'NEON DRIFT', type: 'game', mime_type: 'text/html', size: 12698, status: 'saved' } },
  ],
  ...extra,
});

const renderMessage = (msg: FormattedMessage) =>
  render(
    <ChatMessage
      message={msg}
      threadId="t1"
      isLast={false}
      isLoading={false}
      isPaused={false}
      actions={{ onExecutePlan: () => {}, onOpenImage: () => {} }}
      models={models}
      editDefaults={{ mode: 'auto', model: null }}
    />,
  );

const backend = () =>
  mockBackend({
    'GET /v1/automations/artifacts/art_game': (req) =>
      jsonResponse(req.search.includes('include_content=false') ? { ...meta, content: '' } : { ...meta, content: GAME }),
  });

beforeEach(() => window.history.replaceState(null, '', '/c/t1'));
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe('ChatMessage, schede degli artefatti', () => {
  it('sotto la risposta che ha salvato un artefatto c’è la scheda, con icona, titolo, tipo, dimensione e i tre pulsanti', async () => {
    const { requests } = backend();
    renderMessage(message());
    const card = await screen.findByTestId('artifact-card');
    expect(await within(card).findByText('Pagina HTML · 12,4 KB')).toBeTruthy();
    expect(within(card).getByText('NEON DRIFT')).toBeTruthy();
    expect(within(card).getByRole('button', { name: /Anteprima/ })).toBeTruthy();
    expect(within(card).getByRole('button', { name: /Scarica/ })).toBeTruthy();
    expect(within(card).getByRole('link', { name: /Apri in Artefatti/ })).toBeTruthy();
    // La scheda non scarica il testo: solo l'anteprima o il download lo chiedono
    expect(requests[0].search).toContain('include_content=false');
    // È sotto il testo della risposta
    const text = screen.getByText('Ecco il gioco, lo vedi qui sotto.');
    expect(text.compareDocumentPosition(card) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it('un messaggio senza save_artifact non ha schede e non chiede nulla al backend', () => {
    const { requests } = backend();
    renderMessage(message({ execution_trace: [{ tool_name: 'web_search', result: { artifact_id: 'art_estraneo' } }] }));
    expect(screen.queryByTestId('message-artifacts')).toBeNull();
    expect(requests).toHaveLength(0);
  });

  it('due artefatti salvati: due schede', async () => {
    mockBackend({}, [[/artifacts\/art_(a|b)$/, (req) => jsonResponse({ ...meta, artifact_id: req.path.split('/').pop(), name: req.path.endsWith('_a') ? 'Uno' : 'Due', title: req.path.endsWith('_a') ? 'Uno' : 'Due', content: '' })]]);
    renderMessage(message({ execution_trace: [
      { tool_name: 'save_artifact', result: { artifact_id: 'art_a' } },
      { tool_name: 'save_artifact', result: { artifact_id: 'art_b' } },
    ] }));
    expect(await screen.findAllByTestId('artifact-card')).toHaveLength(2);
    await waitFor(() => expect(screen.getByText('Due')).toBeTruthy());
  });

  it('un artefatto eliminato: la scheda lo dice e non offre pulsanti', async () => {
    mockBackend({});
    renderMessage(message());
    expect(await screen.findByText(/non è più disponibile/)).toBeTruthy();
    expect(screen.queryByRole('button', { name: /Anteprima/ })).toBeNull();
  });

  it('Scarica: chiede il testo e scarica un file .html col nome dell’artefatto', async () => {
    const { requests } = backend();
    const blobs: Blob[] = [];
    URL.createObjectURL = vi.fn((b: Blob) => (blobs.push(b), 'blob:x'));
    URL.revokeObjectURL = vi.fn();
    const downloads: string[] = [];
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
      downloads.push(this.download);
    });
    renderMessage(message());
    const button = await screen.findByRole('button', { name: /Scarica/ });
    await waitFor(() => expect((button as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(button);
    await waitFor(() => expect(downloads).toEqual(['NEON_DRIFT.html']));
    expect(blobs[0].type).toBe('text/html;charset=utf-8');
    expect(await blobs[0].text()).toBe(GAME);
    expect(requests.some((r) => !r.search.includes('include_content=false'))).toBe(true);
    expect(await screen.findByText('Scaricato NEON_DRIFT.html')).toBeTruthy();
  });

  it('Anteprima: apre la finestra con l’HTML nel frame isolato, e Chiudi la richiude', async () => {
    backend();
    const { baseElement } = renderMessage(message());
    const open = await screen.findByRole('button', { name: /Anteprima/ });
    await waitFor(() => expect((open as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(open);
    const dialog = await screen.findByRole('dialog', { name: 'Anteprima: NEON DRIFT' });
    await waitFor(() => expect(baseElement.querySelector('iframe')).toBeTruthy());
    const frame = baseElement.querySelector('iframe')!;
    expect(frame.getAttribute('sandbox')).toBe('allow-scripts');
    expect(within(dialog).getByText("Anteprima isolata: nessun accesso alla rete né all'app")).toBeTruthy();
    fireEvent.click(within(dialog).getByRole('button', { name: "Chiudi l'anteprima" }));
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('la finestra dell’anteprima ha l’opzione schermo intero', async () => {
    backend();
    renderMessage(message());
    const open = await screen.findByRole('button', { name: /Anteprima/ });
    await waitFor(() => expect((open as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(open);
    const dialog = await screen.findByRole('dialog');
    expect(dialog.getAttribute('data-fullscreen')).toBe('false');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Schermo intero' }));
    expect(dialog.getAttribute('data-fullscreen')).toBe('true');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Riduci' }));
    expect(dialog.getAttribute('data-fullscreen')).toBe('false');
  });

  it('Apri in Artefatti: il link porta all’artefatto nell’archivio', async () => {
    backend();
    renderMessage(message());
    const link = await screen.findByRole('link', { name: /Apri in Artefatti/ });
    expect(link.getAttribute('href')).toBe('/automazioni?artefatto=art_game');
    await act(async () => {
      fireEvent.click(link);
    });
    expect(window.location.pathname + window.location.search).toBe('/automazioni?artefatto=art_game');
  });
});
