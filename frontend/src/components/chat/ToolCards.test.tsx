import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { FormattedMessage } from '../../api/chat';
import { jsonResponse, mockBackend } from '../../test/backend';
import { compact, containerStatus, getEvent, listContainers, listEvents, listLabels } from '../../test/toolResults';
import { resetLabelColors } from '../../utils/labelColors';
import * as toolCardsModule from '../../utils/toolCards';
import { ChatMessage } from './ChatMessage';
import { MessageToolCards } from './ToolCards';

beforeEach(() => {
  resetLabelColors();
  window.history.replaceState(null, '', '/c/t1');
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const events = (n: number, perDay = 3) =>
  Array.from({ length: n }, (_, i) =>
    compact(i + 1, { start: `2026-12-${String(20 + Math.floor(i / perDay)).padStart(2, '0')}T${String(8 + (i % perDay)).padStart(2, '0')}:00:00`, end: `2026-12-${String(20 + Math.floor(i / perDay)).padStart(2, '0')}T${String(9 + (i % perDay)).padStart(2, '0')}:00:00` }),
  );

describe('scheda degli eventi', () => {
  it('eventi raggruppati per giorno, con orario, titolo, luogo ed etichetta', () => {
    render(
      <MessageToolCards
        trace={[
          listLabels,
          listEvents([
            compact(1, { start: '2026-12-21T09:00:00', end: '2026-12-21T10:30:00', location: 'Sala prove', label: 'Assenze' }),
            compact(2, { start: '2026-12-20T18:00:00', end: '2026-12-20T19:00:00' }),
            compact(3, { all_day: true, start: '2026-12-21', end: '2026-12-22' }),
          ]),
        ]}
      />,
    );
    const card = screen.getByRole('region', { name: 'Eventi del calendario' });
    const days = within(card).getAllByRole('heading', { level: 4 }).map((h) => h.textContent);
    expect(days).toHaveLength(2);
    expect(days[0]).toContain('20');
    expect(days[1]).toContain('21');
    const rows = within(card).getAllByRole('listitem');
    expect(rows.map((r) => r.textContent)).toEqual([
      expect.stringContaining('18:00–19:00'),
      expect.stringContaining('Tutto il giorno'),
      expect.stringContaining('09:00–10:30'),
    ]);
    // Il giorno 21 è ordinato: il primo evento ha l'orario più presto (tutto il giorno, senza orario, sta in testa)
    expect(rows[2].textContent).toContain('Evento 1');
    expect(rows[2].textContent).toContain('Sala prove');
    expect(rows[2].textContent).toContain('Assenze');
  });

  it('il segno dell\'etichetta ha il colore del calendario (quello di calendar_list_labels, senza leggere altro)', async () => {
    const { fetchMock } = mockBackend({});
    render(<MessageToolCards trace={[listLabels, listEvents([compact(1, { label: 'Assenze' })])]} />);
    const chip = screen.getByTestId('event-label');
    expect(chip.getAttribute('style')).toMatch(/rgba\(220, 38, 38, 0\.15\)/); // #dc2626 al 15%, come nell'agenda
    await new Promise((r) => setTimeout(r, 30));
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('calendar_get_event porta il colore dell\'etichetta con sé', async () => {
    const { fetchMock } = mockBackend({});
    render(<MessageToolCards trace={[getEvent]} />);
    expect(screen.getByTestId('event-label').getAttribute('style')).toMatch(/rgba\(168, 85, 247, 0\.15\)/);
    expect(screen.getByText('Teatro comunale')).toBeTruthy();
    expect(screen.getByText('20:30–23:00')).toBeTruthy();
    await new Promise((r) => setTimeout(r, 30));
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('se il colore manca nella trace, lo legge dall\'elenco delle etichette del calendario (una volta sola)', async () => {
    const { requests } = mockBackend({
      'GET /v1/calendar/labels': () => jsonResponse({ labels: [{ id: 'l1', name: 'Assenze', color: '#16a34a' }] }),
    });
    const trace = [listEvents([compact(1, { label: 'Assenze' }), compact(2, { label: 'Assenze' })])];
    const { unmount } = render(<MessageToolCards trace={trace} />);
    await waitFor(() => expect(screen.getAllByTestId('event-label')[0].getAttribute('style')).toMatch(/rgba\(22, 163, 74, 0\.15\)/));
    unmount();
    render(<MessageToolCards trace={trace} />);
    await waitFor(() => expect(screen.getAllByTestId('event-label')[0].getAttribute('style')).toMatch(/rgba\(22, 163, 74/));
    expect(requests.filter((r) => r.path === '/v1/calendar/labels')).toHaveLength(1);
  });

  it('senza colori disponibili (elenco non raggiungibile) il segno resta, neutro', async () => {
    const { requests } = mockBackend({ 'GET /v1/calendar/labels': () => jsonResponse({ detail: 'no' }, 500) });
    render(<MessageToolCards trace={[listEvents([compact(1, { label: 'Assenze' })])]} />);
    await waitFor(() => expect(requests.length).toBeGreaterThan(0));
    const chip = screen.getByTestId('event-label');
    expect(chip.textContent).toBe('Assenze');
    expect(chip.getAttribute('style')).toBeNull();
  });

  it('ogni evento porta alla vista Calendario con l\'evento aperto', () => {
    render(<MessageToolCards trace={[listEvents([compact(7, { start: '2026-12-20T10:00:00' })])]} />);
    const link = screen.getByRole('link', { name: /Evento 7/ });
    expect(link.getAttribute('href')).toBe('/calendario?evento=uid-7');
    fireEvent.click(link);
    expect(window.location.pathname + window.location.search).toBe('/calendario?evento=uid-7');
  });

  it('dice "N di M eventi" quando il risultato è tagliato, e nient\'altro quando è completo', () => {
    const { unmount } = render(<MessageToolCards trace={[listEvents(events(3), { total: 30, returned: 3, truncated: true, hint: 'Ci sono altri 27 eventi' })]} />);
    expect(screen.getByText('3 di 30 eventi')).toBeTruthy();
    unmount();
    render(<MessageToolCards trace={[listEvents(events(3))]} />);
    expect(screen.queryByText(/ di \d+ eventi/)).toBeNull();
  });

  it('con più di 8 eventi mostra i primi giorni e "Mostra tutti"', () => {
    render(<MessageToolCards trace={[listEvents(events(12, 3))]} />); // 4 giorni da 3
    const card = screen.getByRole('region', { name: 'Eventi del calendario' });
    expect(within(card).getAllByRole('listitem')).toHaveLength(6); // due giorni interi; un terzo porterebbe a 9
    expect(within(card).getAllByRole('heading', { level: 4 })).toHaveLength(2);
    const button = within(card).getByRole('button', { name: 'Mostra tutti (12 eventi)' });
    expect(button.getAttribute('aria-expanded')).toBe('false');
    fireEvent.click(button);
    expect(within(card).getAllByRole('listitem')).toHaveLength(12);
    fireEvent.click(within(card).getByRole('button', { name: 'Mostra meno' }));
    expect(within(card).getAllByRole('listitem')).toHaveLength(6);
  });

  it('un solo giorno con più di 8 eventi si taglia ai primi 8', () => {
    render(<MessageToolCards trace={[listEvents(events(11, 11))]} />);
    expect(screen.getAllByRole('listitem')).toHaveLength(8);
    fireEvent.click(screen.getByRole('button', { name: /Mostra tutti/ }));
    expect(screen.getAllByRole('listitem')).toHaveLength(11);
  });

  it('con 8 eventi o meno non c\'è il pulsante', () => {
    render(<MessageToolCards trace={[listEvents(events(8))]} />);
    expect(screen.getAllByRole('listitem')).toHaveLength(8);
    expect(screen.queryByRole('button')).toBeNull();
  });

  it('i testi sono testo: niente HTML da titolo, luogo ed etichetta', () => {
    const evil = '<img src=x onerror=alert(1)><script>alert(2)</script>';
    const { container } = render(<MessageToolCards trace={[listEvents([compact(1, { summary: evil, location: evil, label: evil })])]} />);
    expect(container.querySelector('script, img')).toBeNull();
    expect(container.textContent).toContain('<script>');
  });
});

describe('scheda dei container', () => {
  it('un segno per container: id, nome, stato col suo colore, RAM e disco', () => {
    render(<MessageToolCards trace={[listContainers()]} />);
    const card = screen.getByRole('region', { name: 'Stato dei container' });
    const chips = within(card).getAllByRole('listitem');
    expect(chips.map((c) => c.getAttribute('data-status'))).toEqual(['running', 'running', 'stopped']);
    expect(chips[0].textContent).toContain('pihole');
    expect(chips[0].textContent).toContain('103');
    expect(chips[0].textContent).toContain('in esecuzione');
    expect(chips[0].textContent).toContain('256 MB / 1 GB');
    expect(chips[2].textContent).toContain('fermo');
    const dot = (chip: HTMLElement) => chip.querySelector('span[aria-hidden="true"]')!.getAttribute('style');
    expect(dot(chips[0])).toContain('--chart-good');
    expect(dot(chips[2])).toContain('--chart-critical');
  });

  it('un altro stato (es. "unknown", "paused") ha il colore dell\'avviso', () => {
    render(<MessageToolCards trace={[listContainers([{ vmid: 200, name: 'strano', status: 'paused', maxmem: 1073741824, mem: 1 }])]} />);
    expect(screen.getByRole('listitem').querySelector('span[aria-hidden="true"]')!.getAttribute('style')).toContain('--chart-warning');
  });

  it('get_container_status mostra anche CPU e disco', () => {
    render(<MessageToolCards trace={[containerStatus]} />);
    const chip = screen.getByRole('listitem');
    expect(chip.textContent).toContain('CPU7,1%');
    expect(chip.textContent).toContain('RAM3,5 GB / 4 GB');
    expect(chip.textContent).toContain('Disco5 GB / 20 GB');
  });

  it('con più di 8 container mostra i primi e "Mostra tutti"', () => {
    const many = Array.from({ length: 11 }, (_, i) => ({ vmid: 100 + i, name: `ct${i}`, status: 'running', mem: 1, maxmem: 1073741824 }));
    render(<MessageToolCards trace={[listContainers(many)]} />);
    expect(screen.getAllByRole('listitem')).toHaveLength(8);
    fireEvent.click(screen.getByRole('button', { name: 'Mostra tutti (11)' }));
    expect(screen.getAllByRole('listitem')).toHaveLength(11);
  });

  it('il nome del container è testo', () => {
    const { container } = render(<MessageToolCards trace={[listContainers([{ vmid: 1, name: '<img src=x onerror=alert(1)>', status: 'running' }])]} />);
    expect(container.querySelector('img')).toBeNull();
  });
});

describe('robustezza', () => {
  it('niente scheda (nemmeno il contenitore) senza passi riusciti di un tool noto', () => {
    const { container } = render(<MessageToolCards trace={[{ tool_name: 'web_search', args: {}, result: { results: [] } }, { ...listEvents([compact(1)]), error: 'x' }]} />);
    expect(container.firstChild).toBeNull();
  });

  it('un risultato malformato non rompe la pagina', () => {
    const { container } = render(<MessageToolCards trace={[{ tool_name: 'calendar_list_events', args: {}, result: { events: [{ uid: 1 }, null] } }]} />);
    expect(container.firstChild).toBeNull();
  });

  it('un errore nel disegno di una scheda toglie quella scheda, non le altre né la pagina', () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    vi.spyOn(toolCardsModule.CARD_PARSERS, 'list_containers').mockReturnValue({ kind: 'containers', guests: [null as never] });
    render(<MessageToolCards trace={[listContainers(), listEvents([compact(1)])]} />);
    expect(screen.queryByRole('region', { name: 'Stato dei container' })).toBeNull();
    expect(screen.getByRole('region', { name: 'Eventi del calendario' })).toBeTruthy();
  });
});

describe('nel messaggio', () => {
  const message = (extra: Partial<FormattedMessage> = {}): FormattedMessage => ({
    id: 'a1', sender: 'assistant', timestamp: '10:00', content: 'Ecco gli eventi: due prove e una recita.',
    execution_trace: [listEvents([compact(1)]), { tool_name: 'save_artifact', args: {}, result: { artifact_id: 'art_x', title: 'Rapporto', mime_type: 'text/markdown', size: 40 } }] as FormattedMessage['execution_trace'],
    ...extra,
  });
  const renderMessage = (msg: FormattedMessage, isLoading = false) =>
    render(
      <ChatMessage message={msg} threadId="t1" isLast={isLoading} isLoading={isLoading} isPaused={false} actions={{ onExecutePlan: () => {}, onOpenImage: () => {} }}
        models={{ defaultModel: null } as never} editDefaults={{ mode: 'auto', model: null }} />,
    );

  it('le schede stanno sotto la risposta, prima delle schede dei file', async () => {
    mockBackend({});
    renderMessage(message());
    const cards = screen.getByTestId('message-tool-cards');
    const artifacts = screen.getByTestId('message-artifacts');
    expect(screen.getByText(/Ecco gli eventi/).compareDocumentPosition(cards) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(cards.compareDocumentPosition(artifacts) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(within(cards).getByRole('link', { name: /Evento 1/ })).toBeTruthy();
  });

  it('un messaggio dell\'utente o senza passi adatti non ha schede', () => {
    renderMessage(message({ execution_trace: [{ tool_name: 'web_search', args: {}, result: {} }] }));
    expect(screen.queryByTestId('message-tool-cards')).toBeNull();
    cleanup();
    renderMessage(message({ sender: 'user' }));
    expect(screen.queryByTestId('message-tool-cards')).toBeNull();
  });

  it('non compaiono mentre il messaggio aspetta ancora la risposta', () => {
    renderMessage(message({ content: '', reasoning_content: undefined }), true);
    expect(screen.queryByTestId('message-tool-cards')).toBeNull();
  });
});
