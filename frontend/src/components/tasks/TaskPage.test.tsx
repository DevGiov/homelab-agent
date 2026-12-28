import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import type { TaskEvent } from '../../api/tasks';
import { jsonResponse, mockBackend, openSseResponse } from '../../test/backend';
import { TaskPage } from './TaskPage';

beforeAll(() => {
  Element.prototype.scrollIntoView = vi.fn();
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.history.replaceState(null, '', '/');
});

const step = (id: number, phase: string, index: number, tool: string, extra: Record<string, unknown> = {}): TaskEvent => ({
  id,
  ts: `2026-12-14T10:00:${String(id).padStart(2, '0')}Z`,
  type: 'step',
  data: { phase, index, tool, summary: `${tool}(…)`, ok: phase === 'end' ? true : null, ...extra },
});

const detail = (extra: Record<string, unknown> = {}) => ({
  task_id: 'tsk_a',
  thread_id: 't1',
  request: 'Controlla lo spazio disco dei container',
  mode: 'act',
  status: 'completed',
  provider: 'llamacpp',
  created_at: '2026-12-14T10:00:00Z',
  started_at: '2026-12-14T10:00:02Z',
  finished_at: '2026-12-14T10:00:29Z',
  steps_done: 2,
  current_step: null,
  approvals: [],
  effects: { total: 0, reversible: 0 },
  request_info: {
    model: 'qwen-coder',
    security_mode: 'auto',
    delegation: 'always',
    route_decision: { mode: 'act', web_search_needed: false, effort: 'long' },
  },
  result_message_id: 'r1',
  events: [
    { id: 1, ts: '2026-12-14T10:00:01Z', type: 'status', data: { status: 'working' } },
    step(2, 'start', 1, 'list_containers', { args_preview: '{"node": "pve"}', note: 'Elenco i container.' }),
    step(3, 'end', 1, 'list_containers', { args_preview: '{"node": "pve"}', result_preview: '[{"vmid": 101}]', duration_ms: 850 }),
    step(4, 'start', 2, 'exec_lxc_command'),
    step(5, 'end', 2, 'exec_lxc_command'),
    { id: 6, ts: '2026-12-14T10:00:29Z', type: 'status', data: { status: 'completed' } },
  ],
  ...extra,
});

const messages = [
  { id: 'u1', sender: 'user', content: 'Controlla lo spazio disco dei container', timestamp: '10:00' },
  { id: 'c1', sender: 'assistant', content: 'Ci penso io.', timestamp: '10:00', task: { task_id: 'tsk_a', status: 'completed', request: 'x' } },
  { id: 'r1', sender: 'assistant', content: 'Tutti i container hanno spazio.', timestamp: '10:01', task_id: 'tsk_a' },
];

const approvalMessage = {
  id: 'p1',
  sender: 'assistant',
  content: 'Confermi lo stop del container 101?',
  timestamp: '10:00',
  task_id: 'tsk_a',
  execution_trace: [{ tool_name: 'stop_container', approval_required: true, request_id: 'req_1', command_preview: 'stop 101' }],
};

function backend(task: () => Record<string, unknown>, thread: unknown[] = messages, extra: Parameters<typeof mockBackend>[0] = {}) {
  return mockBackend({
    'GET /v1/tasks/tsk_a': () => jsonResponse(task()),
    'GET /v1/tasks/tsk_a/stream': () => jsonResponse({ detail: 'no' }, 404),
    'GET /v1/threads/t1': () => jsonResponse({ thread_id: 't1', messages: thread }),
    'GET /v1/models': () => jsonResponse({ providers: [], default: null }),
    ...extra,
  });
}

describe('TaskPage', () => {
  it('mostra intestazione, richiesta e cronologia dagli eventi salvati, e il risultato', async () => {
    backend(() => detail());
    render(<TaskPage taskId="tsk_a" />);
    expect(await screen.findByText('Fatto')).toBeTruthy();

    const facts = within(screen.getByRole('region', { name: 'Stato del task' }));
    expect(facts.getByText('llamacpp · qwen-coder')).toBeTruthy();
    expect(facts.getByText('Auto')).toBeTruthy();
    expect(facts.getByText('Sempre')).toBeTruthy();
    expect(facts.getByText('27 s')).toBeTruthy();
    expect(facts.getByText('2')).toBeTruthy();

    const request = screen.getByRole('region', { name: 'Richiesta' });
    expect(within(request).getByText('Controlla lo spazio disco dei container')).toBeTruthy();
    expect(within(request).getByText('Modalità: Azione · Ricerca web: no · Impegno: lungo')).toBeTruthy();

    const steps = screen.getAllByTestId('timeline-step');
    expect(steps).toHaveLength(2);
    expect(within(steps[0]).getByText('Elenco i container.')).toBeTruthy();
    expect(within(steps[0]).getByText('list_containers')).toBeTruthy();
    expect(within(steps[0]).getByText('{"node": "pve"}')).toBeTruthy();
    expect(within(steps[0]).getByTestId('step-result').textContent).toContain('[{"vmid": 101}]');
    expect(within(steps[0]).getByText('850 ms')).toBeTruthy();
    // Un passo di un task vecchio, senza anteprime né durata, si legge con il solo tool
    expect(within(steps[1]).getByText('exec_lxc_command')).toBeTruthy();
    expect(within(steps[1]).getByLabelText('Riuscito')).toBeTruthy();
    expect(screen.getAllByTestId('timeline-status').map((s) => s.textContent)).toEqual([
      expect.stringContaining('Stato: In corso'),
      expect.stringContaining('Stato: Fatto'),
    ]);

    const result = screen.getByRole('region', { name: 'Risultato' });
    expect(await within(result).findByText('Tutti i container hanno spazio.')).toBeTruthy();
    // La conversazione è a un link di distanza; un task finito non ha il campo nota
    expect(screen.getByRole('link', { name: /Torna alla conversazione/ }).getAttribute('href')).toBe('/c/t1');
    expect(screen.queryByLabelText('Aggiungi una nota')).toBeNull();
  });

  it('il risultato di un task che ha salvato un file mostra la scheda dell\'artefatto (W24)', async () => {
    const withArtifact = [
      ...messages.slice(0, 2),
      {
        ...messages[2],
        execution_trace: [{ tool_name: 'save_artifact', result: { artifact_id: 'art_t', title: 'Rapporto', mime_type: 'text/markdown', size: 40 } }],
      },
    ];
    backend(() => detail(), withArtifact, {
      'GET /v1/automations/artifacts/art_t': () =>
        jsonResponse({ artifact_id: 'art_t', name: 'Rapporto', title: 'Rapporto', type: 'report', mime_type: 'text/markdown', storage_uri: '/d/art_t_rapporto.md',
          run_id: 'manual_or_direct', created_at: '2026-12-15T10:00:00Z', size: 40, source: 'chat', thread_id: 't1', task_id: 'tsk_a', content: '' }),
    });
    render(<TaskPage taskId="tsk_a" />);
    const result = await screen.findByRole('region', { name: 'Risultato' });
    const card = await within(result).findByTestId('artifact-card');
    expect(await within(card).findByText('Markdown · 40 B')).toBeTruthy();
    expect(within(card).getByRole('button', { name: /Anteprima/ })).toBeTruthy();
    expect(within(card).getByRole('link', { name: /Apri in Artefatti/ }).getAttribute('href')).toBe('/automazioni?artefatto=art_t');
  });

  it('il risultato di un task che ha letto eventi e container mostra le schede dei dati (W25)', async () => {
    const withCards = [
      ...messages.slice(0, 2),
      {
        ...messages[2],
        execution_trace: [
          { tool_name: 'calendar_list_events', args: { start_date: '2026-12-20' }, result: { status: 'success', total: 1, returned: 1, events: [{ uid: 'ev-1', summary: 'Prova costumi', start: '2026-12-20T10:00:00', end: '2026-12-20T11:00:00', all_day: false, calendar: 'Personale' }] } },
          { tool_name: 'proxmox-mcp__get_container_status', args: { vmid: 101 }, result: { vmid: 101, name: 'nas', status: 'running', cpu: 0.02, mem: 1073741824, maxmem: 2147483648 } },
        ],
      },
    ];
    backend(() => detail(), withCards);
    render(<TaskPage taskId="tsk_a" />);
    const result = await screen.findByRole('region', { name: 'Risultato' });
    const cards = await within(result).findByTestId('message-tool-cards');
    expect(within(cards).getByRole('link', { name: /Prova costumi/ }).getAttribute('href')).toBe('/calendario?evento=ev-1');
    expect(within(cards).getByRole('region', { name: 'Stato dei container' }).textContent).toContain('nas');
  });

  it('segue lo stream mentre il task lavora: passo in corso, nota di avanzamento, passo chiuso con anteprime', async () => {
    let events: TaskEvent[] = [{ id: 1, ts: '2026-12-14T10:00:01Z', type: 'status', data: { status: 'working' } }];
    let sse!: ReturnType<typeof openSseResponse>;
    backend(
      () => detail({ status: 'working', finished_at: null, result_message_id: null, steps_done: events.filter((e) => e.data.phase === 'end').length, events }),
      messages.slice(0, 2),
      {
        'GET /v1/tasks/tsk_a/stream': (_req, init) => {
          sse = openSseResponse([{ type: 'sync', status: 'running', execution_trace: [], progress_note: null }], init?.signal);
          return sse;
        },
      }
    );
    render(<TaskPage taskId="tsk_a" />);
    await screen.findByText('Nessun passo ancora.');
    await waitFor(() => expect(sse).toBeTruthy());
    expect(screen.getByText('Il risultato comparirà qui quando il task ha finito.')).toBeTruthy();

    events = [...events, step(2, 'start', 1, 'web_search', { args_preview: '{"query": "meteo"}' })];
    act(() => sse.push([{ type: 'progress', text: 'Cerco il meteo di domani.', index: 1 }, { type: 'step', phase: 'start', index: 1, tool: 'web_search', summary: 'web_search(…)', ok: null, args_preview: '{"query": "meteo"}', note: 'Cerco il meteo di domani.' }]));
    const running = await screen.findByTestId('timeline-step');
    expect(running.getAttribute('data-state')).toBe('running');
    expect(within(running).getByText('{"query": "meteo"}')).toBeTruthy();
    expect(within(running).getByText('Cerco il meteo di domani.')).toBeTruthy();
    expect(screen.getByTestId('live-note').textContent).toBe('Cerco il meteo di domani.');

    events = [...events, step(3, 'end', 1, 'web_search', { args_preview: '{"query": "meteo"}', result_preview: '{"hits": 5}', duration_ms: 2300 })];
    act(() => sse.push([{ type: 'step', phase: 'end', index: 1, tool: 'web_search', summary: 'web_search(…)', ok: true, args_preview: '{"query": "meteo"}', result_preview: '{"hits": 5}', duration_ms: 2300, note: 'Cerco il meteo di domani.' }]));
    await waitFor(() => expect(screen.getByTestId('timeline-step').getAttribute('data-state')).toBe('done'));
    expect(screen.getByTestId('step-result').textContent).toContain('{"hits": 5}');
    expect(screen.getByText('2,3 s')).toBeTruthy();
    // Il passo non è in due righe, e la nota di avanzamento è passata nel passo
    expect(screen.getAllByTestId('timeline-step')).toHaveLength(1);
    expect(screen.queryByTestId('live-note')).toBeNull();
    // Il task lavora: ci sono i comandi e il campo nota
    expect(screen.getByRole('button', { name: /Pausa/ })).toBeTruthy();
    expect(screen.getByLabelText('Aggiungi una nota')).toBeTruthy();
    act(() => sse.end());
  });

  it('un\'approvazione in attesa ha la scheda con i pulsanti, al suo posto nella cronologia', async () => {
    const waiting = detail({
      status: 'input_required',
      finished_at: null,
      result_message_id: null,
      current_step: 'stop_container(…)',
      approvals: [{ request_id: 'req_1', message_id: 'p1', decision: null }],
      events: [
        step(2, 'start', 1, 'list_containers'),
        step(3, 'end', 1, 'list_containers'),
        step(4, 'start', 2, 'stop_container'),
        { id: 5, ts: '2026-12-14T10:00:05Z', type: 'approval', data: { request_id: 'req_1', message_id: 'p1' } },
      ],
    });
    backend(() => waiting, [...messages.slice(0, 2), approvalMessage], {
      'POST /v1/approvals/req_1/resolve': () => jsonResponse({ request_id: 'req_1', status: 'approved', resumed: true }),
    });
    render(<TaskPage taskId="tsk_a" />);
    const approval = await screen.findByTestId('timeline-approval');
    expect(await within(approval).findByRole('button', { name: 'Sì' })).toBeTruthy();
    const items = screen.getByRole('list', { name: 'Cronologia del task' }).children;
    // Il passo che aspetta è segnato, e la richiesta viene dopo di lui
    expect(items[1].getAttribute('data-state')).toBe('waiting');
    expect(items[2]).toBe(approval);

    // Premuto Sì resta la riga, con la scelta, anche mentre il registro del task non la riporta ancora
    fireEvent.click(within(approval).getByRole('button', { name: 'Sì' }));
    expect(await within(approval).findByRole('button', { name: /^Autorizzato:/ })).toBeTruthy();
    expect(within(approval).queryByRole('button', { name: 'No' })).toBeNull();
  });

  it('un\'approvazione decisa mostra l\'esito, senza pulsanti', async () => {
    backend(
      () =>
        detail({
          approvals: [{ request_id: 'req_1', message_id: 'p1', decision: 'denied' }],
          events: [step(4, 'start', 2, 'stop_container'), { id: 5, ts: '2026-12-14T10:00:05Z', type: 'approval', data: { request_id: 'req_1', message_id: 'p1' } }, { id: 6, ts: '2026-12-14T10:00:06Z', type: 'approval', data: { request_id: 'req_1', decision: 'denied' } }, step(7, 'end', 2, 'stop_container', { ok: false })],
        }),
      [...messages, approvalMessage]
    );
    render(<TaskPage taskId="tsk_a" />);
    const row = await screen.findByTestId('approval-row');
    expect(row.textContent).toContain('stop 101');
    expect(row.textContent).toContain('rifiutata');
    expect(screen.queryByRole('button', { name: 'Sì' })).toBeNull();
  });

  it('un task fallito: nessun passo "in corso", il passo rimasto aperto è interrotto, c\'è l\'errore come risultato', async () => {
    backend(
      () =>
        detail({
          status: 'failed',
          status_reason: 'server MCP irraggiungibile',
          current_step: null,
          result_message_id: 'e1',
          events: [step(2, 'start', 1, 'exec_lxc_command', { args_preview: '{"command": "df -h"}' })],
        }),
      [...messages.slice(0, 2), { id: 'e1', sender: 'assistant', content: 'Il task non è andato a buon fine: server MCP irraggiungibile', timestamp: '10:01', task_id: 'tsk_a', isError: true }]
    );
    render(<TaskPage taskId="tsk_a" />);
    expect(await screen.findByText('Non riuscito')).toBeTruthy();
    expect(screen.getByTestId('timeline-step').getAttribute('data-state')).toBe('interrupted');
    expect(screen.queryByText(/In corso:/)).toBeNull();
    expect(await within(screen.getByRole('region', { name: 'Risultato' })).findByText(/Il task non è andato a buon fine/)).toBeTruthy();
  });

  it('note aggiunte, modifiche con il loro stato di annullamento e comandi di un task finito', async () => {
    backend(() =>
      detail({
        effects: { total: 1, reversible: 1 },
        events: [
          { id: 1, ts: '2026-12-14T10:00:01Z', type: 'note', data: { text: 'Usa la cartella nuova', source: 'web' } },
          { id: 2, ts: '2026-12-14T10:00:02Z', type: 'effect', data: { summary: 'Crea evento cena', tool: 'create_event', reversible: true } },
        ],
      })
    );
    render(<TaskPage taskId="tsk_a" />);
    await screen.findByText('Fatto');
    expect(within(screen.getByRole('list', { name: 'Note aggiunte dopo' })).getByText('Usa la cartella nuova')).toBeTruthy();
    expect(screen.getByTestId('timeline-note').textContent).toContain('Usa la cartella nuova');
    expect(screen.getByTestId('timeline-effect').textContent).toContain('annullabile');
    expect(screen.getByRole('button', { name: 'Annulla quello che ha fatto' })).toBeTruthy();
  });

  it('un task che non esiste lo dice', async () => {
    mockBackend({ 'GET /v1/tasks/tsk_a': () => jsonResponse({ detail: { code: 'not_found' } }, 404), 'GET /v1/models': () => jsonResponse({ providers: [], default: null }) });
    render(<TaskPage taskId="tsk_a" />);
    expect((await screen.findByRole('alert')).textContent).toBe('Questa attività non esiste più.');
  });

  it('sul telefono e sul desktop: un solo titolo di pagina e sezioni con nome', async () => {
    backend(() => detail());
    render(<TaskPage taskId="tsk_a" onOpenMobileSidebar={() => {}} />);
    await screen.findByText('Fatto');
    expect(screen.getByRole('heading', { level: 2, name: 'Attività' })).toBeTruthy();
    for (const name of ['Richiesta', 'Cronologia', 'Risultato']) expect(screen.getByRole('region', { name })).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Apri menu principale' })).toBeTruthy();
    fireEvent.click(screen.getByRole('link', { name: /Torna alla conversazione/ }));
    expect(window.location.pathname).toBe('/c/t1');
  });
});
