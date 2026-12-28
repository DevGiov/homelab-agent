import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ExecutorModels, ExecutorsInfo } from '../../api/executors';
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
    { id: 'claude', name: 'Claude Code', enabled: true, available: true, running: 0, today: 1, commands: false, local: false, resume: false },
    { id: 'agy', name: 'agy (Gemini)', enabled: false, available: true, running: 0, today: 0, commands: false, local: false, resume: false },
    { id: 'grok', name: 'Grok', enabled: true, available: false, running: 0, today: 0, commands: false, local: false, resume: false },
  ],
  limits: {},
  runner: { reachable: true, error: null },
  ...extra,
});

const REPOS = { repos: [{ path: 'progetti/agent-projects', branch: 'main', kind: 'own' }, { path: 'hackathon/demo', branch: 'main', kind: 'own' }] };

const MODELS: ExecutorModels = {
  models: [
    { name: 'big-32b', context: 131072, loaded: true, configured: false },
    { name: 'base-70b', context: 65536, loaded: false, configured: true },
  ],
  default: 'big-32b',
  in_use: 'big-32b',
  reason: null,
};

/** Una CLI con il modello in casa, prima di quella di sempre. */
const withLocal = () =>
  info({
    clis: [
      { id: 'opencode', name: 'OpenCode', enabled: true, available: true, running: 0, today: 0, commands: true, local: true, resume: true },
      { id: 'claude', name: 'Claude Code', enabled: true, available: true, running: 0, today: 1, commands: false, local: false, resume: false },
    ],
  });

const PUBLISHED = { remote: 'https://github.com/acme/widgets.git', compare_url: 'https://github.com/acme/widgets/compare/abc...agent/j1?expand=1', at: '2026-12-01T11:00:00+00:00' };
const PUBLISHED_EXTERNAL = {
  job_id: 'j1',
  branch: 'agent/j1',
  diff_stat: ' a.py | 2 +-',
  changed_paths: ['a.py'],
  commit: 'abc',
  tests: null,
  seconds: 12,
  branch_deleted: false,
};

const conflict = (code: string, extra: Record<string, unknown> = {}, status = 409) =>
  jsonResponse({ detail: { code, message: 'testo del backend', ...extra } }, status);

const branch = (name: string, ahead: number, behind: number) => ({ name, sha: 'abc1234', date: '2026-12-20T10:00:00+01:00', subject: `Lavoro su ${name}`, ahead, behind });
const BRANCHES = { repo: 'hackathon/demo', default: 'main', fetched: true, fetch_error: null, branches: [branch('wip/studio/notifiche', 2, 1), branch('agent/j9', 1, 0)] };

function setup(opts: { info?: ExecutorsInfo; tasks?: TaskSummary[]; detail?: Record<string, unknown>; create?: (r: RecordedRequest) => Response; publish?: (r: RecordedRequest) => Response; threadId?: string | null; branches?: () => Response; approved?: string[]; models?: ExecutorModels } = {}) {
  const onChanged = vi.fn();
  const backend = mockBackend({
    'GET /v1/executors': () => jsonResponse(opts.info ?? info()),
    'GET /v1/executors/repos': () => jsonResponse(REPOS),
    'GET /v1/executors/branches': opts.branches ?? (() => jsonResponse(BRANCHES)),
    'GET /v1/executors/models': () => jsonResponse(opts.models ?? MODELS),
    'GET /v1/settings/executors': () => jsonResponse({ approved_repos: { value: opts.approved ?? [], source: 'default' } }),
    'POST /v1/tasks/external': opts.create ?? (() => jsonResponse(task('n', 'submitted', { executor: 'claude', repo: 'hackathon/demo' }), 201)),
    'GET /v1/tasks/t1': () => jsonResponse({ ...task('t1', 'completed'), events: [], ...opts.detail }),
    'POST /v1/tasks/t1/revert': () => jsonResponse(task('t1', 'completed')),
    'POST /v1/tasks/t1/publish': opts.publish ?? (() => jsonResponse(task('t1', 'completed', { executor: 'agy', external: { ...PUBLISHED_EXTERNAL, published: PUBLISHED } }))),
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

describe('TasksPanel: i nomi degli agenti', () => {
  it('vengono dall\'elenco del runner, con una richiesta sola; un agente che non c\'è più resta con il suo id', async () => {
    const { requests } = setup({
      info: info({ clis: [{ id: 'alfa', name: 'Alfa Code', enabled: true, available: true, running: 0, today: 0, commands: true, local: true, resume: false }] }),
      tasks: [task('a', 'completed', { executor: 'alfa', repo: 'hackathon/demo' }), task('b', 'completed', { executor: 'vecchio' })],
    });
    await waitFor(() => expect(screen.getAllByTestId('external-label')[0].textContent).toBe('Alfa Code · hackathon/demo'));
    expect(screen.getAllByTestId('external-label')[1].textContent).toBe('vecchio');
    expect(requests.filter((r) => r.path === '/v1/executors')).toHaveLength(1);
  });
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
    // Senza repository non c'è ancora niente da cui partire né da pubblicare
    expect(form().queryByLabelText('Parti da')).toBeNull();
    expect(form().queryByLabelText('Pubblica il ramo alla fine')).toBeNull();
    fireEvent.change(form().getByLabelText('Cerca un repository'), { target: { value: 'hack' } });
    const options = within(form().getByLabelText('Repository', { selector: 'select' })).getAllByRole('option');
    expect(options.map((o) => o.textContent)).toEqual(['hackathon/demo']);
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

describe('TasksPanel: annullare le modifiche di un task del nostro ciclo', () => {
  const finished = () => task('t1', 'completed', { effects: { total: 2, reversible: 2 } });

  it('la conferma elenca le modifiche, caricando gli eventi del task prima (T-8)', async () => {
    const { requests } = setup({
      tasks: [finished()],
      detail: {
        events: [
          { id: 11, ts: 't', type: 'effect', data: { reversible: true, summary: 'creato l\'evento «cena»' } },
          { id: 12, ts: 't', type: 'effect', data: { reversible: true, summary: 'spostato il file a.txt' } },
          { id: 13, ts: 't', type: 'revert', data: { ok: true, effect: 12 } },
        ],
      },
    });
    fireEvent.click(await screen.findByRole('button', { name: 'Annulla quello che ha fatto' }));
    const dialog = await screen.findByRole('alertdialog');
    expect(dialog.textContent).toContain('Annullo le 2 modifiche del task?');
    expect(dialog.textContent).toContain('- creato l\'evento «cena»');
    // Quella già annullata non si elenca
    expect(dialog.textContent).not.toContain('spostato il file a.txt');
    expect(requests.some((r) => r.method === 'GET' && r.path === '/v1/tasks/t1')).toBe(true);
    expect(requests.some((r) => r.path === '/v1/tasks/t1/revert')).toBe(false);
  });

  it('senza modifiche negli eventi la conferma c\'è lo stesso e dice solo quante sono', async () => {
    setup({ tasks: [finished()] });
    fireEvent.click(await screen.findByRole('button', { name: 'Annulla quello che ha fatto' }));
    expect((await screen.findByRole('alertdialog')).textContent).toContain('Annullo le 2 modifiche del task? Quelle senza');
  });
});

describe('TasksPanel: pubblicare il ramo', () => {
  const external = { ...PUBLISHED_EXTERNAL, published: null as typeof PUBLISHED | null };
  const done = (extra: Record<string, unknown> = {}, ext: Record<string, unknown> = {}) =>
    task('t1', 'completed', { executor: 'agy', repo: 'progetti/agent-projects', effects: { total: 1, reversible: 1 }, external: { ...external, ...ext }, ...extra });
  const publishRequests = (requests: RecordedRequest[]) => requests.filter((r) => r.method === 'POST' && r.path === '/v1/tasks/t1/publish');

  it('il pulsante apre la conferma con titolo, testo e pulsante, e non pubblica prima della risposta', async () => {
    const { requests } = setup({ tasks: [done()] });
    fireEvent.click(await screen.findByRole('button', { name: 'Pubblica il ramo' }));
    const dialog = await screen.findByRole('alertdialog');
    expect(dialog.textContent).toContain('Pubblicare il ramo agent/j1?');
    expect(dialog.textContent).toContain(
      "Il ramo va sul remoto origin del repository progetti/agent-projects, così com'è, senza toccare il ramo principale. Se il repository è pubblico, il codice sarà visibile a tutti."
    );
    expect(publishRequests(requests)).toHaveLength(0);
    fireEvent.click(within(dialog).getByRole('button', { name: 'Annulla' }));
    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull());
    expect(publishRequests(requests)).toHaveLength(0);
  });

  it('un ramo che cambia la CI lo dice prima di pubblicare', async () => {
    setup({ tasks: [done({}, { changed_paths: ['a.py', '.github/workflows/ci.yml'] })] });
    fireEvent.click(await screen.findByRole('button', { name: 'Pubblica il ramo' }));
    expect((await screen.findByRole('alertdialog')).textContent).toContain('cambia i file della CI');
  });

  it('confermando pubblica, rilegge l\'elenco e mostra dove e quando, con il link che si apre in una nuova scheda', async () => {
    const { requests, onChanged } = setup({ tasks: [done()] });
    fireEvent.click(await screen.findByRole('button', { name: 'Pubblica il ramo' }));
    fireEvent.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Pubblica' }));
    await waitFor(() => expect(publishRequests(requests)).toHaveLength(1));
    expect(await screen.findByText(/^Pubblicato su/)).toBeTruthy();
    expect(screen.getByText(/^Pubblicato su/).textContent).toContain('https://github.com/acme/widgets.git');
    expect(onChanged).toHaveBeenCalled();
    expect(screen.queryByRole('button', { name: 'Pubblica il ramo' })).toBeNull();
    const link = screen.getByRole('link', { name: 'Apri il confronto' }) as HTMLAnchorElement;
    expect(link.getAttribute('href')).toBe(PUBLISHED.compare_url);
    expect(link.getAttribute('target')).toBe('_blank');
    expect(link.getAttribute('rel')).toBe('noopener noreferrer');
  });

  it('un ramo già pubblicato mostra lo stato, nessun pulsante, e il link solo se c\'è', async () => {
    setup({ tasks: [done({}, { published: { ...PUBLISHED, compare_url: null } })] });
    expect(await screen.findByText(/^Pubblicato su/)).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Pubblica il ramo' })).toBeNull();
    expect(screen.queryByRole('link', { name: 'Apri il confronto' })).toBeNull();
  });

  it('un link che non è https non si mostra', async () => {
    setup({ tasks: [done({}, { published: { ...PUBLISHED, compare_url: 'javascript:alert(1)' } })] });
    await screen.findByText(/^Pubblicato su/);
    expect(screen.queryByRole('link', { name: 'Apri il confronto' })).toBeNull();
  });

  it.each([
    ['nessun commit', { commit: null }, {}],
    ['ramo eliminato', { branch_deleted: true }, {}],
    ['task attivo', {}, { status: 'working' }],
  ])('niente pulsante: %s', async (_name, ext, extra) => {
    setup({ tasks: [task('t1', (extra as { status?: string }).status ?? 'completed', { executor: 'agy', repo: 'r', external: { ...external, ...ext } })] });
    await screen.findByTestId('external-label');
    expect(screen.queryByRole('button', { name: 'Pubblica il ramo' })).toBeNull();
  });

  it('un task del nostro ciclo non ha il pulsante', async () => {
    setup({ tasks: [task('t4', 'completed')] });
    await screen.findByText('Richiesta t4');
    expect(screen.queryByRole('button', { name: 'Pubblica il ramo' })).toBeNull();
  });

  it.each([
    ['nothing_to_publish', 409, 'non c\'è niente da pubblicare'],
    ['branch_deleted', 409, 'Il ramo è stato eliminato'],
    ['no_remote', 409, 'non ha un remoto origin'],
    ['publish_rejected', 409, 'Il remoto ha rifiutato il ramo'],
    ['publish_failed', 502, 'Il push non è riuscito'],
    ['runner_unreachable', 502, 'Il runner non risponde'],
    ['not_external', 409, 'non è un lavoro di un agente esterno'],
  ])('l\'errore %s ha un messaggio italiano accanto alla riga e il pulsante resta', async (code, status, text) => {
    setup({ tasks: [done()], publish: () => conflict(code, {}, status as number) });
    fireEvent.click(await screen.findByRole('button', { name: 'Pubblica il ramo' }));
    fireEvent.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Pubblica' }));
    expect((await screen.findByRole('alert')).textContent).toContain(text);
    expect(screen.getByRole('button', { name: 'Pubblica il ramo' })).toBeTruthy();
  });

  it('"Elimina il ramo" su un ramo pubblicato dice che si elimina anche quello remoto', async () => {
    setup({ tasks: [done({}, { published: PUBLISHED })] });
    fireEvent.click(await screen.findByRole('button', { name: 'Elimina il ramo' }));
    const dialog = await screen.findByRole('alertdialog');
    expect(dialog.textContent).toContain('si elimina anche il ramo remoto su https://github.com/acme/widgets.git');
  });

  it('"Elimina il ramo" su un ramo non pubblicato non parla del remoto', async () => {
    setup({ tasks: [done()] });
    fireEvent.click(await screen.findByRole('button', { name: 'Elimina il ramo' }));
    expect((await screen.findByRole('alertdialog')).textContent).not.toContain('remoto');
  });

  it('dopo l\'eliminazione del ramo lo stato pubblicato sparisce', async () => {
    setup({ tasks: [done({ reverted_at: '2026-12-01T12:00:00+00:00', revert_done: true }, { published: PUBLISHED, branch_deleted: true })] });
    await screen.findByText(/^Ramo eliminato il /);
    expect(screen.queryByText(/^Pubblicato su/)).toBeNull();
  });
});

describe('TasksPanel: la riga di un task in generale', () => {
  const finished = (status: string, extra: Record<string, unknown> = {}) =>
    task('t1', status, {
      started_at: '2026-12-14T10:00:00Z',
      finished_at: '2026-12-14T10:02:05Z',
      steps_done: 3,
      current_step: 'exec_lxc_command(vmid: 101, "command": "df -h")',
      ...extra,
    });

  it('la richiesta apre la pagina del task, e un link a parte la conversazione', async () => {
    setup({ tasks: [task('t1', 'working')] });
    const page = await screen.findByRole('link', { name: 'Richiesta t1' });
    expect(page.getAttribute('href')).toBe('/attivita/t1');
    const chat = screen.getByRole('link', { name: 'Apri la conversazione' });
    expect(chat.getAttribute('href')).toBe('/c/th_t1');
    fireEvent.click(page);
    expect(window.location.pathname).toBe('/attivita/t1');
    fireEvent.click(chat);
    expect(window.location.pathname).toBe('/c/th_t1');
    window.history.replaceState(null, '', '/');
  });

  it('un task finito mostra durata e passi', async () => {
    setup({ tasks: [finished('completed')] });
    await screen.findByText('3 passi fatti');
    expect(screen.getByText('2 min 5 s')).toBeTruthy();
  });

  it.each(['failed', 'canceled', 'completed'])('un task %s non mostra "In corso", anche se il backend manda ancora il passo', async (status) => {
    setup({ tasks: [finished(status)] });
    await screen.findByText('3 passi fatti');
    expect(screen.queryByText(/In corso:/)).toBeNull();
    expect(screen.queryByText(/df -h/)).toBeNull();
  });

  it('un task che lavora mostra il passo in corso', async () => {
    setup({ tasks: [finished('working', { finished_at: null })] });
    expect((await screen.findByText(/In corso:/)).textContent).toContain('df -h');
  });
});

describe('TasksPanel: ramo di partenza, pubblicazione e doppio lavoro', () => {
  const chooseRepo = async (path = 'hackathon/demo') => {
    fireEvent.change(form().getByLabelText('Repository', { selector: 'select' }), { target: { value: path } });
    await form().findByRole('option', { name: 'wip/studio/notifiche (2 commit avanti, 1 indietro)' });
  };
  const write = () => fireEvent.change(form().getByLabelText('Richiesta'), { target: { value: 'Continua' } });
  const start = () => fireEvent.click(form().getByRole('button', { name: /Avvia il lavoro/ }));

  it('"Parti da" offre il ramo dichiarato e i rami del remoto; ramo e pubblicazione partono con la richiesta', async () => {
    const { requests } = setup();
    await openForm();
    await chooseRepo();
    const select = form().getByLabelText('Parti da') as HTMLSelectElement;
    expect(Array.from(select.options).map((o) => o.text)).toEqual(['Ramo principale (main)', 'wip/studio/notifiche (2 commit avanti, 1 indietro)', 'agent/j9 (1 commit avanti)']);
    expect(requests.find((r) => r.path === '/v1/executors/branches')!.search).toBe('?repo=hackathon%2Fdemo');
    fireEvent.change(select, { target: { value: 'agent/j9' } });
    fireEvent.click(form().getByLabelText('Pubblica il ramo alla fine'));
    write();
    start();
    await waitFor(() => expect(posts(requests)).toHaveLength(1));
    expect(posts(requests)[0].body).toEqual({ thread_id: null, cli: 'claude', repo: 'hackathon/demo', request: 'Continua', base_ref: 'agent/j9', publish: true });
  });

  it('cambiando repository ramo e pubblicazione si azzerano', async () => {
    const { requests } = setup();
    await openForm();
    await chooseRepo();
    fireEvent.change(form().getByLabelText('Parti da'), { target: { value: 'agent/j9' } });
    fireEvent.click(form().getByLabelText('Pubblica il ramo alla fine'));
    await chooseRepo('progetti/agent-projects');
    expect((form().getByLabelText('Parti da') as HTMLSelectElement).value).toBe('');
    expect((form().getByLabelText('Pubblica il ramo alla fine') as HTMLInputElement).checked).toBe(false);
    write();
    start();
    await waitFor(() => expect(posts(requests)).toHaveLength(1));
    expect(posts(requests)[0].body).toEqual({ thread_id: null, cli: 'claude', repo: 'progetti/agent-projects', request: 'Continua' });
  });

  it('per un repository approvato la casella è una frase e non si manda publish', async () => {
    const { requests } = setup({ approved: ['hackathon/demo'] });
    await openForm();
    await chooseRepo();
    expect(await form().findByText('Si pubblica da solo: il repository è fra quelli approvati.')).toBeTruthy();
    expect(form().queryByLabelText('Pubblica il ramo alla fine')).toBeNull();
    write();
    start();
    await waitFor(() => expect(posts(requests)).toHaveLength(1));
    expect(posts(requests)[0].body.publish).toBeUndefined();
  });

  it('already_working: chiede conferma e reinvia con allow_double; con "Annulla" non parte niente', async () => {
    let confirmed = false;
    const { requests, onChanged } = setup({
      create: (r) => (r.body.allow_double ? ((confirmed = true), jsonResponse(task('n', 'submitted'), 201)) : conflict('already_working', { can_override: true })),
    });
    await openForm();
    await chooseRepo();
    write();
    start();
    const dialog = () => within(screen.getByRole('alertdialog'));
    await screen.findByRole('alertdialog');
    expect(dialog().getByText(/Un agente sta già lavorando/)).toBeTruthy();
    fireEvent.click(dialog().getByRole('button', { name: 'Annulla' }));
    await waitFor(() => expect((form().getByRole('button', { name: /Avvia il lavoro/ }) as HTMLButtonElement).disabled).toBe(false));
    expect(posts(requests)).toHaveLength(1);
    expect(form().queryByRole('alert')).toBeNull();
    start();
    fireEvent.click(await screen.findByRole('button', { name: 'Avvia lo stesso' }));
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
    expect(confirmed).toBe(true);
    expect(posts(requests)).toHaveLength(3);
    expect(posts(requests)[2].body.allow_double).toBe(true);
    expect(posts(requests)[2].body.allow_exit).toBeUndefined();
  });

  it('uscita dei dati e doppio lavoro insieme: due conferme, l\'ultima richiesta ha tutti e due i sì', async () => {
    const { requests, onChanged } = setup({
      create: (r) =>
        !r.body.allow_exit
          ? conflict('flow_denied', { can_override: true, message: 'Ci sono dati interni.' })
          : !r.body.allow_double
            ? conflict('already_working', { can_override: true })
            : jsonResponse(task('n', 'submitted'), 201),
    });
    await openForm();
    await chooseRepo();
    write();
    start();
    fireEvent.click(await screen.findByRole('button', { name: 'Invia lo stesso' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Avvia lo stesso' }));
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
    expect(posts(requests)[2].body).toMatchObject({ allow_exit: true, allow_double: true });
  });

  it('un errore del ramo sta accanto a "Parti da", uno dell\'agente accanto ad "Agente"', async () => {
    let code = 'bad_base_ref';
    setup({ create: () => conflict(code, {}, 422) });
    await openForm();
    await chooseRepo();
    write();
    start();
    const alert = await form().findByRole('alert');
    expect(alert.textContent).toBe('Il ramo di partenza non si trova: scegline un altro.');
    expect(alert.parentElement!.contains(form().getByLabelText('Parti da'))).toBe(true);
    code = 'offline_unsupported';
    start();
    await waitFor(() => expect(form().getByRole('alert').textContent).toContain('senza rete'));
    expect(form().getByRole('alert').parentElement!.contains(form().getByLabelText('Agente'))).toBe(true);
  });

  it('dice quando il remoto non risponde e quando l\'elenco dei rami manca', async () => {
    setup({ branches: () => jsonResponse({ ...BRANCHES, fetched: false, fetch_error: 'timeout' }) });
    await openForm();
    await chooseRepo();
    expect(form().getByText(/Il remoto non risponde/)).toBeTruthy();
    cleanup();
    setup({ branches: () => conflict('runner_unreachable', {}, 502) });
    await openForm();
    fireEvent.change(form().getByLabelText('Repository', { selector: 'select' }), { target: { value: 'hackathon/demo' } });
    expect((await form().findByRole('alert')).textContent).toBe('Elenco dei rami non disponibile. Il runner non risponde: controlla che sia acceso e raggiungibile.');
  });

  it('l\'agente proposto è l\'ultimo usato, se è ancora acceso', async () => {
    const two = info({
      clis: ['alfa', 'beta'].map((id) => ({ id, name: id.toUpperCase(), enabled: true, available: true, running: 0, today: 0, commands: false, local: false, resume: false })),
    });
    localStorage.setItem('externalTask.lastCli', 'beta');
    setup({ info: two });
    await openForm();
    expect((form().getByLabelText('Agente') as HTMLSelectElement).value).toBe('beta');
    cleanup();
    localStorage.setItem('externalTask.lastCli', 'sparito');
    setup({ info: two });
    await openForm();
    expect((form().getByLabelText('Agente') as HTMLSelectElement).value).toBe('alfa');
  });

  it('la riga di un lavoro dice da dove è partito e se si pubblica da solo', async () => {
    setup({ tasks: [task('a', 'working', { executor: 'claude', base_ref: 'wip/studio/notifiche', publish: true }), task('b', 'completed', { executor: 'claude', publish: true })] });
    const rows = await screen.findAllByRole('listitem');
    expect(rows[0].textContent).toContain('Partito da wip/studio/notifiche');
    expect(rows[0].textContent).toContain('Alla fine il ramo si pubblica da solo.');
    expect(rows[1].textContent).not.toContain('Partito da');
    expect(rows[1].textContent).not.toContain('si pubblica da solo');
  });
});

describe('TasksPanel: il modello di una CLI in casa', () => {
  const chooseRepo = () => fireEvent.change(form().getByLabelText('Repository', { selector: 'select' }), { target: { value: 'hackathon/demo' } });
  const modelSelect = () => form().getByLabelText('Modello') as HTMLSelectElement;
  const loaded = () => form().findByRole('option', { name: 'base-70b · 64K' });
  const send = async (requests: RecordedRequest[]) => {
    chooseRepo();
    fireEvent.change(form().getByLabelText('Richiesta'), { target: { value: 'Continua' } });
    fireEvent.click(form().getByRole('button', { name: /Avvia il lavoro/ }));
    await waitFor(() => expect(posts(requests)).toHaveLength(1));
    return posts(requests)[0].body;
  };
  const WARNING = 'Caricarlo scarica quello in uso: circa un minuto.';

  it('propone quello caricato e poi l\'elenco con il contesto; senza scelta non manda un modello', async () => {
    const { requests } = setup({ info: withLocal() });
    await openForm();
    await loaded();
    expect(Array.from(modelSelect().options).map((o) => o.text)).toEqual(['Quello caricato adesso (big-32b)', 'big-32b · 128K', 'base-70b · 64K']);
    expect(modelSelect().value).toBe('');
    expect(form().queryByText(WARNING)).toBeNull();
    expect(await send(requests)).toEqual({ thread_id: null, cli: 'opencode', repo: 'hackathon/demo', request: 'Continua' });
  });

  it('scegliendo un modello non caricato avvisa, e lo manda con la richiesta', async () => {
    const { requests } = setup({ info: withLocal() });
    await openForm();
    await loaded();
    fireEvent.change(modelSelect(), { target: { value: 'big-32b' } });
    expect(form().queryByText(WARNING)).toBeNull();
    fireEvent.change(modelSelect(), { target: { value: 'base-70b' } });
    expect(form().getByText(WARNING)).toBeTruthy();
    expect(await send(requests)).toMatchObject({ cli: 'opencode', model: 'base-70b' });
  });

  it('senza niente di caricato il predefinito non è «caricato» e non c\'è niente da scaricare', async () => {
    const idle = { ...MODELS, models: MODELS.models.map((m) => ({ ...m, loaded: false })), default: 'base-70b', in_use: null };
    setup({ info: withLocal(), models: idle });
    await openForm();
    await loaded();
    expect(modelSelect().options[0].text).toBe('Quello predefinito (base-70b)');
    fireEvent.change(modelSelect(), { target: { value: 'big-32b' } });
    expect(form().queryByText(WARNING)).toBeNull();
  });

  it('avvisa anche senza scelta, se il predefinito non è quello in uso', async () => {
    setup({ info: withLocal(), models: { ...MODELS, default: 'base-70b', in_use: 'altro', models: MODELS.models.map((m) => ({ ...m, loaded: false })) } });
    await openForm();
    await loaded();
    expect(form().getByText(WARNING)).toBeTruthy();
  });

  it('per le altre CLI il campo non c\'è e l\'elenco non si chiede; tornando a una locale si rilegge', async () => {
    const { requests } = setup({ info: withLocal() });
    const asked = () => requests.filter((r) => r.path === '/v1/executors/models').length;
    await openForm();
    await loaded();
    fireEvent.change(modelSelect(), { target: { value: 'base-70b' } });
    fireEvent.change(form().getByLabelText('Agente'), { target: { value: 'claude' } });
    expect(form().queryByLabelText('Modello')).toBeNull();
    expect(asked()).toBe(1);
    fireEvent.change(form().getByLabelText('Agente'), { target: { value: 'opencode' } });
    await loaded();
    expect(asked()).toBe(2);
    fireEvent.change(form().getByLabelText('Agente'), { target: { value: 'claude' } });
    expect(await send(requests)).toEqual({ thread_id: null, cli: 'claude', repo: 'hackathon/demo', request: 'Continua' });
  });

  it('senza l\'elenco dice perché e il lavoro parte lo stesso', async () => {
    const { requests } = setup({ info: withLocal(), models: { models: [], default: null, in_use: null, reason: 'Il runner non risponde.' } });
    await openForm();
    expect(await form().findByText('Elenco dei modelli non disponibile. Il runner non risponde.')).toBeTruthy();
    expect(Array.from(modelSelect().options).map((o) => o.text)).toEqual(['Lo sceglie il runner']);
    expect(await send(requests)).toEqual({ thread_id: null, cli: 'opencode', repo: 'hackathon/demo', request: 'Continua' });
  });

  it('la riga di un lavoro dice il modello chiesto e poi quello usato', async () => {
    setup({
      tasks: [
        task('a', 'working', { executor: 'opencode', model: 'base-70b' }),
        task('b', 'completed', { executor: 'opencode', model: null, external: { ...PUBLISHED_EXTERNAL, model: 'big-32b' } }),
        task('c', 'completed', { executor: 'claude' }),
      ],
    });
    const rows = await screen.findAllByRole('listitem');
    expect(rows[0].textContent).toContain('Modello: base-70b');
    expect(rows[1].textContent).toContain('Modello: big-32b');
    expect(rows[2].textContent).not.toContain('Modello');
  });
});
