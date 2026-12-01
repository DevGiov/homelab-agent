import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ExecutorsInfo } from '../../api/executors';
import type { TaskSummary } from '../../api/tasks';
import { jsonResponse, mockBackend, type RecordedRequest } from '../../test/backend';
import { TasksPanel } from './TasksPanel';

const task = (id: string, status: string, extra: Record<string, unknown> = {}): TaskSummary =>
  ({
    task_id: id,
    thread_id: `th_${id}`,
    request: `Richiesta ${id}`,
    mode: 'act',
    status,
    steps_done: 0,
    current_step: null,
    created_at: '2026-11-30T10:00:00Z',
    ...extra,
  }) as TaskSummary;

const info = (extra: Partial<ExecutorsInfo> = {}): ExecutorsInfo => ({
  ready: true,
  clis: [
    { id: 'claude', name: 'Claude Code', enabled: true, available: true, running: 0, today: 1 },
    { id: 'agy', name: 'agy (Gemini)', enabled: false, available: true, running: 0, today: 0 },
    { id: 'grok', name: 'Grok', enabled: true, available: false, running: 0, today: 0 },
  ],
  limits: {},
  runner: { reachable: true, error: null },
  ...extra,
});

const REPOS = { repos: [{ path: 'progetti/agent-projects', branch: 'main', kind: 'own' }, { path: 'hackathon/demo', branch: 'main', kind: 'own' }] };

const conflict = (code: string, extra: Record<string, unknown> = {}, status = 409) =>
  jsonResponse({ detail: { code, message: 'testo del backend', ...extra } }, status);

function setup(opts: { info?: ExecutorsInfo; tasks?: TaskSummary[]; create?: (r: RecordedRequest) => Response; threadId?: string | null } = {}) {
  const onChanged = vi.fn();
  const backend = mockBackend({
    'GET /v1/executors': () => jsonResponse(opts.info ?? info()),
    'GET /v1/executors/repos': () => jsonResponse(REPOS),
    'POST /v1/tasks/external': opts.create ?? (() => jsonResponse(task('n', 'submitted', { executor: 'claude', repo: 'hackathon/demo' }), 201)),
    'POST /v1/tasks/t1/revert': () => jsonResponse(task('t1', 'completed')),
  });
  render(<TasksPanel tasks={opts.tasks ?? []} threadId={opts.threadId ?? null} onClose={() => {}} onChanged={onChanged} />);
  return { ...backend, onChanged };
}

const posts = (requests: RecordedRequest[]) => requests.filter((r) => r.method === 'POST' && r.path === '/v1/tasks/external');

async function openForm() {
  fireEvent.click(await screen.findByRole('button', { name: 'Nuovo lavoro esterno' }));
  await screen.findByRole('option', { name: 'hackathon/demo' });
}
const form = () => within(screen.getByRole('form', { name: 'Nuovo lavoro esterno' }));
function fillAndSend(text = 'Aggiungi i test') {
  const select = form().getByLabelText('Repository', { selector: 'select' }) as HTMLSelectElement;
  if (!select.value) fireEvent.change(select, { target: { value: REPOS.repos[0].path } });
  fireEvent.change(form().getByLabelText('Richiesta'), { target: { value: text } });
  fireEvent.click(form().getByRole('button', { name: /Avvia il lavoro/ }));
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  localStorage.clear();
});

describe('TasksPanel: nuovo lavoro esterno', () => {
  it('il pulsante non compare se gli agenti esterni non sono pronti', async () => {
    const { requests } = setup({ info: info({ ready: false }) });
    await waitFor(() => expect(requests.some((r) => r.path === '/v1/executors')).toBe(true));
    expect(screen.queryByRole('button', { name: 'Nuovo lavoro esterno' })).toBeNull();
  });

  it('il modulo offre solo gli agenti accesi e disponibili e filtra i repository', async () => {
    setup();
    await openForm();
    expect(form().getAllByRole('option').map((o) => o.textContent)).toEqual(['Claude Code', 'Scegli un repository', 'progetti/agent-projects', 'hackathon/demo']);
    fireEvent.change(form().getByLabelText('Cerca un repository'), { target: { value: 'hack' } });
    expect(form().getAllByRole('option').map((o) => o.textContent)).toEqual(['Claude Code', 'hackathon/demo']);
  });

  it('invia agente, repository e richiesta; senza conversazione thread_id è null; poi rilegge l\'elenco', async () => {
    const { requests, onChanged } = setup();
    await openForm();
    fireEvent.change(form().getByLabelText('Repository', { selector: 'select' }), { target: { value: 'hackathon/demo' } });
    fillAndSend('  Aggiungi i test ');
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
    expect(posts(requests)[0].body).toEqual({ thread_id: null, cli: 'claude', repo: 'hackathon/demo', request: 'Aggiungi i test' });
    expect(screen.queryByRole('form', { name: 'Nuovo lavoro esterno' })).toBeNull();
  });

  it('la prima volta nessun repository è scelto: il pulsante resta spento finché non se ne sceglie uno', async () => {
    const { requests } = setup();
    await openForm();
    const select = form().getByLabelText('Repository', { selector: 'select' }) as HTMLSelectElement;
    expect(select.value).toBe('');
    expect(form().getByRole('option', { name: 'Scegli un repository' })).toBeTruthy();
    fireEvent.change(form().getByLabelText('Richiesta'), { target: { value: 'Aggiungi i test' } });
    expect((form().getByRole('button', { name: /Avvia il lavoro/ }) as HTMLButtonElement).disabled).toBe(true);
    expect(posts(requests)).toHaveLength(0);
  });

  it('dopo un invio riuscito il modulo riparte dall\'ultimo repository usato', async () => {
    const { onChanged } = setup();
    await openForm();
    fireEvent.change(form().getByLabelText('Repository', { selector: 'select' }), { target: { value: 'hackathon/demo' } });
    fireEvent.change(form().getByLabelText('Richiesta'), { target: { value: 'Aggiungi i test' } });
    fireEvent.click(form().getByRole('button', { name: /Avvia il lavoro/ }));
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
    await openForm();
    expect((form().getByLabelText('Repository', { selector: 'select' }) as HTMLSelectElement).value).toBe('hackathon/demo');
  });

  it('con una conversazione aperta usa il suo thread_id', async () => {
    const { requests } = setup({ threadId: 'th_aperto' });
    await openForm();
    fillAndSend();
    await waitFor(() => expect(posts(requests)).toHaveLength(1));
    expect(posts(requests)[0].body.thread_id).toBe('th_aperto');
  });

  it('non invia una richiesta vuota', async () => {
    const { requests } = setup();
    await openForm();
    expect(form().getByRole('button', { name: /Avvia il lavoro/ }).hasAttribute('disabled')).toBe(true);
    expect(posts(requests)).toHaveLength(0);
  });

  it('flow_denied con can_override: conferma con il messaggio, poi reinvia con allow_exit', async () => {
    let n = 0;
    const { requests, onChanged } = setup({
      create: () => (n++ === 0 ? conflict('flow_denied', { can_override: true, message: 'La conversazione contiene dati interni. Inviarli a Claude Code?' }) : jsonResponse(task('n', 'submitted'), 201)),
    });
    await openForm();
    fillAndSend();
    const dialog = await screen.findByRole('alertdialog');
    expect(dialog.textContent).toContain('La conversazione contiene dati interni');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Invia lo stesso' }));
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
    expect(posts(requests).map((r) => r.body.allow_exit)).toEqual([undefined, true]);
  });

  it('flow_denied con can_override: annullando la conferma non reinvia', async () => {
    const { requests } = setup({ create: () => conflict('flow_denied', { can_override: true }) });
    await openForm();
    fillAndSend();
    fireEvent.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Annulla' }));
    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull());
    expect(posts(requests)).toHaveLength(1);
  });

  it('flow_denied senza can_override: solo il messaggio, nessuna conferma', async () => {
    const { requests } = setup({ create: () => conflict('flow_denied', { can_override: false, message: 'Un segreto non esce mai.' }) });
    await openForm();
    fillAndSend();
    expect((await screen.findByRole('alert')).textContent).toBe('Un segreto non esce mai.');
    expect(screen.queryByRole('alertdialog')).toBeNull();
    expect(posts(requests)).toHaveLength(1);
  });

  it.each([
    ['executors_disabled', 409, 'Gli agenti esterni non sono attivi'],
    ['cli_disabled', 409, 'Questo agente è spento'],
    ['unknown_repo', 409, 'non è tra quelli che il runner offre'],
    ['runner_unreachable', 502, 'Il runner non risponde'],
    ['daily_limit', 409, 'limite di lavori di oggi'],
  ])('l\'errore %s ha un messaggio italiano accanto al modulo', async (code, status, text) => {
    setup({ create: () => conflict(code, {}, status as number) });
    await openForm();
    fillAndSend();
    expect((await screen.findByRole('alert')).textContent).toContain(text);
    expect(screen.queryByRole('form', { name: 'Nuovo lavoro esterno' })).not.toBeNull();
  });
});

describe('TasksPanel: la riga di un task esterno', () => {
  const external = {
    job_id: 'j1',
    branch: 'agent/j1',
    diff_stat: ' a.py | 2 +-\n 1 file changed',
    changed_paths: ['a.py'],
    commit: 'abc',
    tests: { command: ['pytest'], exit_code: 0, timed_out: false },
    seconds: 12,
    branch_deleted: false,
  };
  const done = (extra: Record<string, unknown> = {}) =>
    task('t1', 'completed', { executor: 'agy', repo: 'progetti/agent-projects', effects: { total: 1, reversible: 1 }, external, ...extra });

  it('mostra CLI e repository, il ramo e il diff richiudibile', async () => {
    setup({ tasks: [done()] });
    expect((await screen.findByTestId('external-label')).textContent).toBe('agy (Gemini) · progetti/agent-projects');
    expect(screen.getByText('agent/j1')).toBeTruthy();
    expect(screen.queryByText(/1 file changed/)).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: /Modifiche/ }));
    expect(screen.getByText(/1 file changed/).tagName).toBe('PRE');
    fireEvent.click(screen.getByRole('button', { name: /Modifiche/ }));
    expect(screen.queryByText(/1 file changed/)).toBeNull();
  });

  it.each([
    [{ command: ['x'], exit_code: 0, timed_out: false }, 'Test passati'],
    [{ command: ['x'], exit_code: 2, timed_out: false }, 'Test falliti (codice 2)'],
    [{ command: ['x'], exit_code: null, timed_out: true }, 'Test oltre il tempo'],
  ])('esito dei test %#', async (tests, label) => {
    setup({ tasks: [done({ external: { ...external, tests } })] });
    expect(await screen.findByText(label)).toBeTruthy();
  });

  it('dopo il ritorno indietro dice che il ramo è stato eliminato', async () => {
    setup({ tasks: [done({ reverted_at: '2026-12-01T00:20:31+00:00', revert_done: true, external: { ...external, branch_deleted: true } })] });
    expect(await screen.findByText(/^Ramo eliminato il /)).toBeTruthy();
    expect(screen.queryByText(/^Annullate il /)).toBeNull();
  });

  it('senza test (tests null) non scrive nulla sui test', async () => {
    setup({ tasks: [done({ external: { ...external, tests: null } })] });
    await screen.findByTestId('external-label');
    expect(screen.queryByText(/^Test /)).toBeNull();
  });

  it('un task esterno attivo non ha il pulsante di pausa ma si può annullare', async () => {
    setup({ tasks: [task('t2', 'working', { executor: 'claude', repo: 'hackathon/demo', external: null })] });
    await screen.findByTestId('external-label');
    expect(screen.queryByRole('button', { name: /Pausa/ })).toBeNull();
    expect(screen.getByRole('button', { name: /Annulla/ })).toBeTruthy();
  });

  it('un task del nostro ciclo ha ancora la pausa', async () => {
    setup({ tasks: [task('t3', 'working')] });
    expect(await screen.findByRole('button', { name: /Pausa/ })).toBeTruthy();
    expect(screen.queryByTestId('external-label')).toBeNull();
  });

  it('il ritorno indietro si chiama "Elimina il ramo" e passa dalla conferma', async () => {
    const { requests } = setup({ tasks: [done()] });
    expect(screen.queryByRole('button', { name: 'Annulla quello che ha fatto' })).toBeNull();
    fireEvent.click(await screen.findByRole('button', { name: 'Elimina il ramo' }));
    const dialog = await screen.findByRole('alertdialog');
    expect(dialog.textContent).toContain('Elimino il ramo');
    expect(requests.some((r) => r.path === '/v1/tasks/t1/revert')).toBe(false);
    fireEvent.click(within(dialog).getByRole('button', { name: 'Elimina il ramo' }));
    await waitFor(() => expect(requests.some((r) => r.method === 'POST' && r.path === '/v1/tasks/t1/revert')).toBe(true));
  });
});
