import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ExecutorsInfo } from '../../api/executors';
import type { ApproveCheck, ProjectDetail, ProjectFile, ProjectItem, ProjectPhase } from '../../api/projects';
import type { TaskSummary } from '../../api/tasks';
import { jsonResponse, mockBackend, type RecordedRequest } from '../../test/backend';
import { ProjectPage } from './ProjectPage';

const FILES: ProjectFile[] = [
  { path: 'README.md', size: 40, etag: 'e-readme' },
  { path: 'brief.md', size: 12, etag: 'e-brief' },
  { path: 'ricerca/dati.json', size: 2048, etag: 'e-dati' },
];
const CONTENT: Record<string, string> = {
  'README.md': '# Casa nuova\n\nComprare casa entro giugno.\n',
  'brief.md': 'Il brief.\n',
  'ricerca/dati.json': '{"zone": 3}',
};

const task = (id: string, status: string, extra: Record<string, unknown> = {}): TaskSummary =>
  ({ task_id: id, thread_id: `th_${id}`, request: `Richiesta ${id}`, mode: 'act', status, steps_done: 0, current_step: null, created_at: '2026-11-30T10:00:00Z', project: 'casa', ...extra }) as TaskSummary;

const detail = (extra: Partial<ProjectDetail> = {}): ProjectDetail => ({
  slug: 'casa',
  title: 'Casa nuova',
  phase: 'draft',
  code_repo: null,
  code_branch: null,
  thread_id: null,
  created_at: '2026-11-30T10:00:00Z',
  updated_at: '2026-12-01T09:30:00Z',
  items: [],
  files: FILES,
  files_error: null,
  tasks: [],
  events: [],
  ...extra,
});

const INFO: ExecutorsInfo = {
  ready: true,
  clis: [{ id: 'claude', name: 'Claude Code', enabled: true, available: true, running: 0, today: 0, commands: false, local: false, resume: false }],
  limits: {},
  runner: { reachable: true, error: null },
};
const BRANCHES = { repo: 'progetti/sito', default: 'dev', fetched: true, fetch_error: null, branches: [] };
const REPOS = { repos: [{ path: 'hackathon/demo', branch: 'main', kind: 'own' }, { path: 'progetti/sito', branch: 'dev', kind: 'own' }] };

const err = (code: string, extra: Record<string, unknown> = {}, status = 409) => jsonResponse({ detail: { code, message: 'testo del backend', ...extra } }, status);
const SAVED = (etag: string, extra: Record<string, unknown> = {}) => ({ path: 'brief.md', etag, commit: 'abc1234', created: false, pushed: true, push_error: null, ...extra });

interface Opts {
  project?: ProjectDetail | (() => ProjectDetail);
  info?: ExecutorsInfo;
  put?: (r: RecordedRequest) => Response;
  patch?: (r: RecordedRequest) => Response;
  approve?: (r: RecordedRequest) => Response;
  check?: ApproveCheck | (() => Response);
  /** Handler delle azioni del T4b, per percorso (`POST /v1/projects/casa/stop`, ...). */
  extra?: Record<string, (r: RecordedRequest) => Response>;
  external?: (r: RecordedRequest) => Response;
  getFile?: (r: RecordedRequest) => Response;
  detailStatus?: Response;
  /** `repo` di GET /v1/projects: il repository dei progetti del runner. */
  projectsRepo?: string | null;
}

function setup(opts: Opts = {}) {
  const current = () => (typeof opts.project === 'function' ? opts.project() : opts.project ?? detail());
  const backend = mockBackend(
    {
      'GET /v1/projects/casa': () => opts.detailStatus ?? jsonResponse(current()),
      'GET /v1/projects': () => jsonResponse({ available: true, reason: null, repo: opts.projectsRepo ?? null, projects: [] }),
      'PATCH /v1/projects/casa': opts.patch ?? (() => jsonResponse(current())),
      'POST /v1/projects/casa/approve': opts.approve ?? (() => jsonResponse(current())),
      'GET /v1/projects/casa/approve-check': () =>
        typeof opts.check === 'function' ? opts.check() : jsonResponse(opts.check ?? { items: current().items.length, external: 0, exits_above_internal: 0, secrets: 0 }),
      ...Object.fromEntries(Object.entries(opts.extra ?? {}).map(([k, h]) => [k, (r: RecordedRequest) => h(r)])),
      'GET /v1/executors': () => jsonResponse(opts.info ?? INFO),
      'GET /v1/executors/repos': () => jsonResponse(REPOS),
      'GET /v1/executors/branches': () => jsonResponse(BRANCHES),
      'GET /v1/settings/executors': () => jsonResponse({ approved_repos: { value: [], source: 'default' } }),
      'POST /v1/tasks/external': opts.external ?? (() => jsonResponse(task('n', 'submitted'), 201)),
    },
    [
      [
        /^\/v1\/projects\/casa\/files\//,
        (r) => {
          const path = decodeURIComponent(r.path.replace('/v1/projects/casa/files/', ''));
          if (r.method === 'PUT') return opts.put ? opts.put(r) : jsonResponse(SAVED('e-nuovo', { path }));
          if (opts.getFile) return opts.getFile(r);
          return path in CONTENT ? jsonResponse({ path, content: CONTENT[path], size: CONTENT[path].length, etag: `e-${path}` }) : err('file_not_found', {}, 404);
        },
      ],
    ],
  );
  render(<ProjectPage slug="casa" />);
  return backend;
}

const reqs = (requests: RecordedRequest[], method: string, path: string) => requests.filter((r) => r.method === method && r.path === path);
const filesRegion = () => within(screen.getByRole('region', { name: 'File del progetto' }));
const waitLoaded = () => screen.findByRole('heading', { level: 3, name: 'Casa nuova' });

async function openFile(name: string) {
  fireEvent.click(await screen.findByRole('button', { name: new RegExp(`^${name.replace('.', '\\.')}`) }));
  await filesRegion().findByRole('heading', { level: 4, name });
}
async function startEdit(name = 'brief.md') {
  await openFile(name);
  fireEvent.click(await filesRegion().findByRole('button', { name: 'Modifica' }));
  return filesRegion().getByLabelText('Contenuto') as HTMLTextAreaElement;
}

afterEach(() => {
  cleanup();
  localStorage.clear();
  window.history.replaceState(null, '', '/');
});

describe('ProjectPage: intestazione', () => {
  it('mostra titolo, fase, slug e il repository collegato', async () => {
    setup({ project: detail({ phase: 'research', code_repo: 'hackathon/demo', code_branch: 'main' }) });
    await waitLoaded();
    expect(screen.getAllByText('Ricerca').length).toBeGreaterThan(0);
    expect(screen.getByText('casa')).toBeTruthy();
    await waitFor(() => expect((screen.getByLabelText('Repository di codice') as HTMLSelectElement).value).toBe('hackathon/demo'));
  });

  it('il titolo si modifica in linea e salva con PATCH', async () => {
    let title = 'Casa nuova';
    const { requests } = setup({ project: () => detail({ title }), patch: (r) => ((title = r.body.title), jsonResponse(detail({ title }))) });
    await waitLoaded();
    fireEvent.click(screen.getByRole('button', { name: 'Modifica il titolo' }));
    fireEvent.change(screen.getByLabelText('Titolo del progetto'), { target: { value: '  Casa al mare ' } });
    fireEvent.click(screen.getByRole('button', { name: 'Salva il titolo' }));
    expect(await screen.findByRole('heading', { level: 3, name: 'Casa al mare' })).toBeTruthy();
    expect(reqs(requests, 'PATCH', '/v1/projects/casa')[0].body).toEqual({ title: 'Casa al mare' });
  });

  it('Esc annulla la modifica del titolo senza chiamare il backend', async () => {
    const { requests } = setup();
    await waitLoaded();
    fireEvent.click(screen.getByRole('button', { name: 'Modifica il titolo' }));
    fireEvent.keyDown(screen.getByLabelText('Titolo del progetto'), { key: 'Escape' });
    expect(screen.queryByLabelText('Titolo del progetto')).toBeNull();
    expect(reqs(requests, 'PATCH', '/v1/projects/casa')).toHaveLength(0);
  });

  it('collegare un repository manda code_repo e il suo ramo; "Nessuno" li azzera', async () => {
    let repo: string | null = null;
    const { requests } = setup({
      project: () => detail({ code_repo: repo }),
      patch: (r) => ((repo = r.body.code_repo), jsonResponse(detail({ code_repo: repo }))),
    });
    await waitLoaded();
    await screen.findByRole('option', { name: 'progetti/sito' });
    fireEvent.change(screen.getByLabelText('Repository di codice'), { target: { value: 'progetti/sito' } });
    await waitFor(() => expect(reqs(requests, 'PATCH', '/v1/projects/casa')).toHaveLength(1));
    expect(reqs(requests, 'PATCH', '/v1/projects/casa')[0].body).toEqual({ code_repo: 'progetti/sito', code_branch: 'dev' });
    await waitFor(() => expect((screen.getByLabelText('Repository di codice') as HTMLSelectElement).value).toBe('progetti/sito'));
    fireEvent.change(screen.getByLabelText('Repository di codice'), { target: { value: '' } });
    await waitFor(() => expect(reqs(requests, 'PATCH', '/v1/projects/casa')).toHaveLength(2));
    expect(reqs(requests, 'PATCH', '/v1/projects/casa')[1].body).toEqual({ code_repo: null, code_branch: null });
  });

  it('un progetto che non c\'è dà un messaggio e il link per tornare', async () => {
    setup({ detailStatus: err('project_not_found', {}, 404) });
    expect((await screen.findByRole('alert')).textContent).toContain('Il progetto non esiste');
    expect(screen.getByRole('link', { name: /Tutti i progetti/ }).getAttribute('href')).toBe('/progetti');
  });
});

describe('ProjectPage: fasi', () => {
  const phaseState = (start: ProjectPhase) => {
    let phase = start;
    return {
      project: () => detail({ phase }),
      patch: (r: RecordedRequest) => ((phase = r.body.phase), jsonResponse(detail({ phase }))),
      approve: () => ((phase = 'approved'), jsonResponse(detail({ phase }))),
    };
  };
  const bar = () => within(screen.getByRole('region', { name: 'Fasi' }));

  it('la barra ha le 8 fasi con la corrente evidenziata', async () => {
    setup({ project: detail({ phase: 'plan' }) });
    await waitLoaded();
    const items = bar().getAllByRole('listitem');
    expect(items.map((i) => i.textContent)).toEqual(['Bozza', 'Ricerca', 'Contesto', 'Piano', 'Approvato', 'In esecuzione', 'Verifica', 'Fatto']);
    expect(items.filter((i) => i.getAttribute('aria-current') === 'step').map((i) => i.textContent)).toEqual(['Piano']);
  });

  it('"Fase successiva" e "Fase precedente" cambiano la fase con PATCH, senza conferma', async () => {
    const { requests } = setup(phaseState('research'));
    await waitLoaded();
    fireEvent.click(bar().getByRole('button', { name: 'Fase successiva' }));
    await waitFor(() => expect(bar().getAllByRole('listitem').find((i) => i.getAttribute('aria-current'))?.textContent).toBe('Contesto'));
    fireEvent.click(bar().getByRole('button', { name: 'Fase precedente' }));
    await waitFor(() => expect(reqs(requests, 'PATCH', '/v1/projects/casa')).toHaveLength(2));
    expect(reqs(requests, 'PATCH', '/v1/projects/casa').map((r) => r.body)).toEqual([{ phase: 'context' }, { phase: 'research' }]);
    expect(screen.queryByRole('alertdialog')).toBeNull();
  });

  it('ai due capi il pulsante giusto è spento', async () => {
    setup({ project: detail({ phase: 'draft' }) });
    await waitLoaded();
    expect((bar().getByRole('button', { name: 'Fase precedente' }) as HTMLButtonElement).disabled).toBe(true);
    cleanup();
    setup({ project: detail({ phase: 'done' }) });
    await waitLoaded();
    expect((bar().getByRole('button', { name: 'Fase successiva' }) as HTMLButtonElement).disabled).toBe(true);
  });

  it('da "Piano" il pulsante è "Approva il piano": chiede conferma e chiama /approve, non PATCH', async () => {
    const { requests } = setup(phaseState('plan'));
    await waitLoaded();
    expect(bar().queryByRole('button', { name: 'Fase successiva' })).toBeNull();
    fireEvent.click(bar().getByRole('button', { name: 'Approva il piano' }));
    const dialog = await screen.findByRole('alertdialog');
    expect(reqs(requests, 'POST', '/v1/projects/casa/approve')).toHaveLength(0);
    fireEvent.click(within(dialog).getByRole('button', { name: 'Approva' }));
    await waitFor(() => expect(reqs(requests, 'POST', '/v1/projects/casa/approve')).toHaveLength(1));
    expect(reqs(requests, 'PATCH', '/v1/projects/casa')).toHaveLength(0);
    await waitFor(() => expect(bar().getAllByRole('listitem').find((i) => i.getAttribute('aria-current'))?.textContent).toBe('Approvato'));
  });

  it('annullando la conferma non approva niente', async () => {
    const { requests } = setup(phaseState('plan'));
    await waitLoaded();
    fireEvent.click(bar().getByRole('button', { name: 'Approva il piano' }));
    fireEvent.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Annulla' }));
    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull());
    expect(reqs(requests, 'POST', '/v1/projects/casa/approve')).toHaveLength(0);
    expect(reqs(requests, 'PATCH', '/v1/projects/casa')).toHaveLength(0);
  });

  it('da "In esecuzione" si torna a "Piano" (verso "Approvato" il backend rifiuta ogni strada)', async () => {
    const { requests } = setup(phaseState('running'));
    await waitLoaded();
    fireEvent.click(bar().getByRole('button', { name: 'Fase precedente' }));
    await waitFor(() => expect(reqs(requests, 'PATCH', '/v1/projects/casa')).toHaveLength(1));
    expect(reqs(requests, 'PATCH', '/v1/projects/casa')[0].body).toEqual({ phase: 'plan' });
  });

  it('con dei lavori in corso le due fasi accanto sono spente, con il motivo: prima "Ferma" (T-1)', async () => {
    setup({ project: detail({ phase: 'running', items: [item('a', 'running'), item('b', 'planned')] }) });
    await waitLoaded();
    const prev = bar().getByRole('button', { name: 'Fase precedente' }) as HTMLButtonElement;
    const next = bar().getByRole('button', { name: 'Fase successiva' }) as HTMLButtonElement;
    expect([prev.disabled, next.disabled]).toEqual([true, true]);
    expect(prev.title).toBe("Ci sono lavori in corso: ferma prima l'esecuzione");
  });

  it('da "In esecuzione" senza lavori in corso "Fase successiva" è spenta: Verifica arriva da sola (T-2)', async () => {
    setup({ project: detail({ phase: 'running', items: [item('a', 'failed')] }) });
    await waitLoaded();
    const next = bar().getByRole('button', { name: 'Fase successiva' }) as HTMLButtonElement;
    expect(next.disabled).toBe(true);
    expect(next.title).toBe('Verifica arriva da sola quando i lavori sono finiti');
    expect((bar().getByRole('button', { name: 'Fase precedente' }) as HTMLButtonElement).disabled).toBe(false);
  });

  it.each([
    ['already_approved', 'Il piano è già approvato'],
    ['use_approve', 'Approva il piano'],
  ])('l\'errore %s ha un messaggio italiano', async (code, text) => {
    setup({ project: detail({ phase: 'plan' }), approve: () => err(code, {}, 409) });
    await waitLoaded();
    fireEvent.click(bar().getByRole('button', { name: 'Approva il piano' }));
    fireEvent.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Approva' }));
    expect((await screen.findByRole('alert')).textContent).toContain(text);
  });
});

describe('ProjectPage: file', () => {
  it('elenca i file con la dimensione e apre un Markdown come Markdown', async () => {
    const { requests } = setup();
    await waitLoaded();
    const list = within(await screen.findByRole('list', { name: 'Elenco dei file' }));
    expect(list.getAllByRole('button').map((b) => b.textContent)).toEqual(['README.md (40 B)', 'brief.md (12 B)', 'ricerca/dati.json (2,0 KB)']);
    fireEvent.click(list.getByRole('button', { name: /^README\.md/ }));
    expect(await filesRegion().findByText('Comprare casa entro giugno.')).toBeTruthy();
    expect(filesRegion().getByRole('heading', { name: 'Casa nuova' })).toBeTruthy();
    expect(reqs(requests, 'GET', '/v1/projects/casa/files/README.md')).toHaveLength(1);
  });

  it('un file che non è Markdown si legge com\'è; il percorso con cartelle si codifica per segmenti', async () => {
    const { requests } = setup();
    await waitLoaded();
    await openFile('ricerca/dati.json');
    expect((await filesRegion().findByText('{"zone": 3}')).tagName).toBe('PRE');
    expect(requests.some((r) => r.path === '/v1/projects/casa/files/ricerca/dati.json')).toBe(true);
  });

  it('un errore del file ha un messaggio italiano', async () => {
    setup({ getFile: () => err('file_not_found', {}, 404) });
    await waitLoaded();
    fireEvent.click(await screen.findByRole('button', { name: /^brief\.md/ }));
    expect((await filesRegion().findByRole('alert')).textContent).toContain('Il file non esiste');
  });

  it('Modifica apre una textarea col testo; Salva manda contenuto ed etag, poi mostra il nuovo testo e rilegge il progetto', async () => {
    const { requests } = setup({ put: () => jsonResponse(SAVED('e-2')) });
    await waitLoaded();
    const area = await startEdit();
    expect(area.value).toBe('Il brief.\n');
    fireEvent.change(area, { target: { value: 'Il brief nuovo.\n' } });
    const before = reqs(requests, 'GET', '/v1/projects/casa').length;
    fireEvent.click(filesRegion().getByRole('button', { name: 'Salva' }));
    expect(await filesRegion().findByText('Il brief nuovo.')).toBeTruthy();
    const put = reqs(requests, 'PUT', '/v1/projects/casa/files/brief.md');
    expect(put).toHaveLength(1);
    expect(put[0].body).toEqual({ content: 'Il brief nuovo.\n', etag: 'e-brief.md' });
    expect(filesRegion().queryByLabelText('Contenuto')).toBeNull();
    await waitFor(() => expect(reqs(requests, 'GET', '/v1/projects/casa').length).toBe(before + 1));
  });

  it('un secondo salvataggio usa l\'etag che il primo ha restituito', async () => {
    let n = 0;
    const { requests } = setup({ put: () => jsonResponse(SAVED(`e-${++n}`)) });
    await waitLoaded();
    const area = await startEdit();
    fireEvent.change(area, { target: { value: 'uno' } });
    fireEvent.click(filesRegion().getByRole('button', { name: 'Salva' }));
    await filesRegion().findByRole('button', { name: 'Modifica' });
    fireEvent.click(filesRegion().getByRole('button', { name: 'Modifica' }));
    fireEvent.change(filesRegion().getByLabelText('Contenuto'), { target: { value: 'due' } });
    fireEvent.click(filesRegion().getByRole('button', { name: 'Salva' }));
    await waitFor(() => expect(reqs(requests, 'PUT', '/v1/projects/casa/files/brief.md')).toHaveLength(2));
    expect(reqs(requests, 'PUT', '/v1/projects/casa/files/brief.md').map((r) => r.body.etag)).toEqual(['e-brief.md', 'e-1']);
  });

  it('409 conflict: dice "Il file è cambiato nel frattempo: ricarica" e il testo scritto resta', async () => {
    let n = 0;
    let reads = 0;
    const { requests } = setup({
      put: () => (n++ === 0 ? err('conflict', { etag: 'e-altro' }) : jsonResponse(SAVED('e-3'))),
      // La prima lettura apre il file; la seconda, dopo il conflitto, trova la versione di un altro
      getFile: () => jsonResponse(reads++ === 0 ? { path: 'brief.md', content: CONTENT['brief.md'], size: 10, etag: 'e-brief.md' } : { path: 'brief.md', content: 'Versione di un altro.\n', size: 22, etag: 'e-altro' }),
    });
    await waitLoaded();
    const area = await startEdit();
    fireEvent.change(area, { target: { value: 'Il mio testo importante' } });
    fireEvent.click(filesRegion().getByRole('button', { name: 'Salva' }));

    expect((await filesRegion().findByRole('alert')).textContent).toBe('Il file è cambiato nel frattempo: ricarica');
    expect((filesRegion().getByLabelText('Contenuto') as HTMLTextAreaElement).value).toBe('Il mio testo importante');

    // "Ricarica" legge la versione attuale e ne prende l'etag, ma il testo scritto non si tocca
    fireEvent.click(filesRegion().getByRole('button', { name: 'Ricarica' }));
    expect(await filesRegion().findByText('Versione di un altro.')).toBeTruthy();
    expect((filesRegion().getByLabelText('Contenuto') as HTMLTextAreaElement).value).toBe('Il mio testo importante');
    expect(filesRegion().queryByRole('alert')).toBeNull();

    fireEvent.click(filesRegion().getByRole('button', { name: 'Salva' }));
    await waitFor(() => expect(reqs(requests, 'PUT', '/v1/projects/casa/files/brief.md')).toHaveLength(2));
    expect(reqs(requests, 'PUT', '/v1/projects/casa/files/brief.md').map((r) => r.body.etag)).toEqual(['e-brief.md', 'e-altro']);
    expect(await filesRegion().findByText('Il mio testo importante')).toBeTruthy();
  });

  it('pushed: false mostra un avviso discreto, il salvataggio vale', async () => {
    setup({ put: () => jsonResponse(SAVED('e-2', { pushed: false, push_error: 'rete assente' })) });
    await waitLoaded();
    const area = await startEdit();
    fireEvent.change(area, { target: { value: 'nuovo' } });
    fireEvent.click(filesRegion().getByRole('button', { name: 'Salva' }));
    const notice = await filesRegion().findByRole('status');
    expect(notice.textContent).toBe('Salvato, push non riuscito: riprovo alla prossima scrittura');
    expect(filesRegion().getByText('nuovo')).toBeTruthy();
  });

  it('con il push riuscito non c\'è nessun avviso', async () => {
    setup();
    await waitLoaded();
    const area = await startEdit();
    fireEvent.change(area, { target: { value: 'nuovo' } });
    fireEvent.click(filesRegion().getByRole('button', { name: 'Salva' }));
    await filesRegion().findByRole('button', { name: 'Modifica' });
    expect(filesRegion().queryByRole('status')).toBeNull();
  });

  it.each([
    ['too_large', 413, 'troppo grande'],
    ['bad_content', 422, 'non è testo valido'],
    ['bad_path', 422, 'percorso non è valido'],
    ['projects_diverged', 409, 'non è allineato al remoto'],
  ])('l\'errore %s ha un messaggio italiano e il testo resta', async (code, status, text) => {
    setup({ put: () => err(code, {}, status as number) });
    await waitLoaded();
    const area = await startEdit();
    fireEvent.change(area, { target: { value: 'scritto' } });
    fireEvent.click(filesRegion().getByRole('button', { name: 'Salva' }));
    expect((await filesRegion().findByRole('alert')).textContent).toContain(text);
    expect((filesRegion().getByLabelText('Contenuto') as HTMLTextAreaElement).value).toBe('scritto');
  });

  it('flow_denied con can_override: conferma e reinvia con allow_exit; con il no non reinvia', async () => {
    let n = 0;
    const { requests } = setup({ put: () => (n++ === 0 ? err('flow_denied', { can_override: true, message: 'Il testo contiene dati interni.' }) : jsonResponse(SAVED('e-2'))) });
    await waitLoaded();
    const area = await startEdit();
    fireEvent.change(area, { target: { value: 'dati' } });
    fireEvent.click(filesRegion().getByRole('button', { name: 'Salva' }));
    const dialog = await screen.findByRole('alertdialog');
    expect(dialog.textContent).toContain('dati interni');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Salva lo stesso' }));
    await filesRegion().findByRole('button', { name: 'Modifica' });
    expect(reqs(requests, 'PUT', '/v1/projects/casa/files/brief.md').map((r) => r.body.allow_exit)).toEqual([undefined, true]);
  });

  it('flow_denied senza can_override: solo il messaggio', async () => {
    setup({ put: () => err('flow_denied', { can_override: false, message: 'Un segreto non esce mai.' }) });
    await waitLoaded();
    const area = await startEdit();
    fireEvent.change(area, { target: { value: 'sk-123' } });
    fireEvent.click(filesRegion().getByRole('button', { name: 'Salva' }));
    expect((await filesRegion().findByRole('alert')).textContent).toBe('Un segreto non esce mai.');
    expect(screen.queryByRole('alertdialog')).toBeNull();
  });

  it('cambiare file con modifiche non salvate chiede conferma', async () => {
    setup();
    await waitLoaded();
    const area = await startEdit();
    fireEvent.change(area, { target: { value: 'a metà' } });
    fireEvent.click(screen.getByRole('button', { name: /^README\.md/ }));
    const dialog = await screen.findByRole('alertdialog');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Annulla' }));
    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull());
    expect((filesRegion().getByLabelText('Contenuto') as HTMLTextAreaElement).value).toBe('a metà');
    fireEvent.click(screen.getByRole('button', { name: /^README\.md/ }));
    fireEvent.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Scarta' }));
    await filesRegion().findByText('Comprare casa entro giugno.');
  });

  it('i file non raggiungibili: il motivo c\'è, l\'elenco no', async () => {
    setup({ project: detail({ files: null, files_error: 'il runner non risponde' }) });
    await waitLoaded();
    expect((await screen.findAllByRole('alert'))[0].textContent).toContain('il runner non risponde');
    expect(screen.queryByRole('list', { name: 'Elenco dei file' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Nuovo file' })).toBeNull();
  });
});

describe('ProjectPage: nuovo file', () => {
  const form = () => within(screen.getByRole('form', { name: 'Nuovo file' }));
  const tryPath = (path: string) => {
    fireEvent.change(form().getByLabelText('Percorso del file'), { target: { value: path } });
    fireEvent.click(form().getByRole('button', { name: 'Crea il file' }));
  };

  it.each([
    ['../fuori.md', /"\.\."/],
    ['.nascosto/x.md', /nascosti/],
    ['AGENTS.md', /AGENTS\.md/],
    ['note.png', /estensione/],
    ['a/b/c/d/e/f/g.md', /al massimo 6/],
    ['con spazio.md', /non è un nome valido/],
    ['README.md', /Esiste già un file/],
  ])('rifiuta %j prima di inviare', async (path, message) => {
    const { requests } = setup();
    await waitLoaded();
    fireEvent.click(await screen.findByRole('button', { name: 'Nuovo file' }));
    tryPath(path);
    expect((await form().findByRole('alert')).textContent).toMatch(message);
    expect(filesRegion().queryByLabelText('Contenuto')).toBeNull();
    expect(requests.filter((r) => r.method === 'PUT')).toHaveLength(0);
  });

  it('un percorso valido apre una textarea vuota; Salva scrive con etag null e rilegge il progetto', async () => {
    const { requests } = setup({ put: (r) => jsonResponse(SAVED('e-n', { path: 'ricerca/fonti.md', created: true, commit: r.body.content ? 'abc' : null })) });
    await waitLoaded();
    fireEvent.click(await screen.findByRole('button', { name: 'Nuovo file' }));
    tryPath('  ricerca/fonti.md ');
    const area = (await filesRegion().findByLabelText('Contenuto')) as HTMLTextAreaElement;
    expect(area.value).toBe('');
    expect(screen.queryByRole('form', { name: 'Nuovo file' })).toBeNull();
    expect(requests.filter((r) => r.method === 'PUT')).toHaveLength(0);
    fireEvent.change(area, { target: { value: '# Fonti\n' } });
    const before = reqs(requests, 'GET', '/v1/projects/casa').length;
    fireEvent.click(filesRegion().getByRole('button', { name: 'Salva' }));
    await waitFor(() => expect(reqs(requests, 'PUT', '/v1/projects/casa/files/ricerca/fonti.md')).toHaveLength(1));
    const put = reqs(requests, 'PUT', '/v1/projects/casa/files/ricerca/fonti.md')[0];
    expect(put.body).toEqual({ content: '# Fonti\n', etag: null });
    expect(put.body).toHaveProperty('etag', null);
    await waitFor(() => expect(reqs(requests, 'GET', '/v1/projects/casa').length).toBe(before + 1));
    expect(await filesRegion().findByRole('button', { name: 'Modifica' })).toBeTruthy();
  });

  it('se il file esiste già sul runner dice che c\'è già e non offre di ricaricare', async () => {
    setup({ put: () => err('conflict', { etag: 'e-x' }) });
    await waitLoaded();
    fireEvent.click(await screen.findByRole('button', { name: 'Nuovo file' }));
    tryPath('nuovo.md');
    fireEvent.change(await filesRegion().findByLabelText('Contenuto'), { target: { value: 'x' } });
    fireEvent.click(filesRegion().getByRole('button', { name: 'Salva' }));
    expect((await filesRegion().findByRole('alert')).textContent).toContain('Esiste già un file');
    expect(filesRegion().queryByRole('button', { name: 'Ricarica' })).toBeNull();
  });

  it('Annulla chiude il modulo senza scrivere nulla', async () => {
    const { requests } = setup();
    await waitLoaded();
    fireEvent.click(await screen.findByRole('button', { name: 'Nuovo file' }));
    fireEvent.click(form().getByRole('button', { name: 'Annulla' }));
    expect(screen.queryByRole('form', { name: 'Nuovo file' })).toBeNull();
    expect(requests.filter((r) => r.method === 'PUT')).toHaveLength(0);
  });
});

describe('ProjectPage: lavori', () => {
  const taskForm = () => within(screen.getByRole('form', { name: 'Nuovo lavoro esterno' }));
  const external = (r: RecordedRequest) => r.method === 'POST' && r.path === '/v1/tasks/external';

  it('le righe dei lavori sono quelle del pannello Attività', async () => {
    setup({ project: detail({ tasks: [task('t1', 'working', { executor: 'claude', repo: 'hackathon/demo' }), task('t2', 'completed')] }) });
    await waitLoaded();
    const section = within(screen.getByRole('region', { name: 'Lavori del progetto' }));
    expect(section.getByText('Richiesta t1')).toBeTruthy();
    expect(section.getByText('Richiesta t2')).toBeTruthy();
    expect(section.getByTestId('external-label').textContent).toBe('Claude Code · hackathon/demo');
    expect(section.getByRole('button', { name: /Annulla/ })).toBeTruthy();
  });

  it('un lavoro finito con un commit si pubblica anche dalla pagina del progetto', async () => {
    const done = task('t9', 'completed', {
      executor: 'claude',
      repo: 'hackathon/demo',
      external: { job_id: 'j9', branch: 'agent/j9', diff_stat: ' a | 1 +', changed_paths: ['a'], commit: 'abc', tests: null, seconds: 1, branch_deleted: false, published: null },
    });
    setup({ project: detail({ tasks: [done] }) });
    await waitLoaded();
    fireEvent.click(await screen.findByRole('button', { name: 'Pubblica il ramo' }));
    expect((await screen.findByRole('alertdialog')).textContent).toContain('Pubblicare il ramo agent/j9?');
  });

  it('senza lavori lo dice', async () => {
    setup();
    await waitLoaded();
    expect(screen.getByText('Nessun lavoro in questo progetto.')).toBeTruthy();
  });

  it('il pulsante non compare se gli agenti esterni non sono pronti', async () => {
    const { requests } = setup({ info: { ...INFO, ready: false } });
    await waitLoaded();
    await waitFor(() => expect(requests.some((r) => r.path === '/v1/executors')).toBe(true));
    expect(screen.queryByRole('button', { name: 'Nuovo lavoro esterno' })).toBeNull();
  });

  it('il modulo manda il progetto e preseleziona il repository di codice collegato', async () => {
    const { requests } = setup({ project: detail({ code_repo: 'hackathon/demo', code_branch: 'main' }) });
    await waitLoaded();
    fireEvent.click(await screen.findByRole('button', { name: 'Nuovo lavoro esterno' }));
    await taskForm().findByRole('option', { name: 'hackathon/demo' });
    expect((taskForm().getByLabelText('Repository', { selector: 'select' }) as HTMLSelectElement).value).toBe('hackathon/demo');
    fireEvent.change(taskForm().getByLabelText('Richiesta'), { target: { value: 'Cerca tre preventivi' } });
    const before = reqs(requests, 'GET', '/v1/projects/casa').length;
    fireEvent.click(taskForm().getByRole('button', { name: /Avvia il lavoro/ }));
    await waitFor(() => expect(requests.filter(external)).toHaveLength(1));
    expect(requests.filter(external)[0].body).toEqual({ thread_id: null, cli: 'claude', repo: 'hackathon/demo', request: 'Cerca tre preventivi', project: 'casa' });
    // Il progetto si rilegge e il modulo si chiude
    await waitFor(() => expect(reqs(requests, 'GET', '/v1/projects/casa').length).toBe(before + 1));
    expect(screen.queryByRole('form', { name: 'Nuovo lavoro esterno' })).toBeNull();
  });

  it('senza repository collegato propone il repository dei progetti del runner', async () => {
    setup({ projectsRepo: 'progetti/sito' });
    await waitLoaded();
    fireEvent.click(await screen.findByRole('button', { name: 'Nuovo lavoro esterno' }));
    await taskForm().findByRole('option', { name: 'progetti/sito' });
    expect((taskForm().getByLabelText('Repository', { selector: 'select' }) as HTMLSelectElement).value).toBe('progetti/sito');
  });

  it('senza repository collegato il modulo non ne sceglie uno a caso', async () => {
    const { requests } = setup();
    await waitLoaded();
    fireEvent.click(await screen.findByRole('button', { name: 'Nuovo lavoro esterno' }));
    await taskForm().findByRole('option', { name: 'hackathon/demo' });
    expect((taskForm().getByLabelText('Repository', { selector: 'select' }) as HTMLSelectElement).value).toBe('');
    fireEvent.change(taskForm().getByLabelText('Richiesta'), { target: { value: 'Qualcosa' } });
    expect((taskForm().getByRole('button', { name: /Avvia il lavoro/ }) as HTMLButtonElement).disabled).toBe(true);
    expect(requests.filter(external)).toHaveLength(0);
  });

  it('unknown_project ha un messaggio italiano', async () => {
    setup({ project: detail({ code_repo: 'hackathon/demo' }), external: () => err('unknown_project', {}, 422) });
    await waitLoaded();
    fireEvent.click(await screen.findByRole('button', { name: 'Nuovo lavoro esterno' }));
    await taskForm().findByRole('option', { name: 'hackathon/demo' });
    fireEvent.change(taskForm().getByLabelText('Richiesta'), { target: { value: 'Qualcosa' } });
    fireEvent.click(taskForm().getByRole('button', { name: /Avvia il lavoro/ }));
    expect((await taskForm().findByRole('alert')).textContent).toContain('Il progetto non esiste più');
  });
});

describe('ProjectPage: eventi', () => {
  it('elenca gli ultimi eventi in italiano, i più recenti per primi', async () => {
    setup({
      project: detail({
        events: [
          { id: 1, ts: '2026-11-30T10:00:00Z', type: 'created', data: {} },
          { id: 2, ts: '2026-12-01T08:00:00Z', type: 'phase', data: { from: 'draft', to: 'research', by: 'agent' } },
          { id: 3, ts: '2026-12-01T09:00:00Z', type: 'file', data: { path: 'brief.md', commit: 'abcdef1234', by: 'user' } },
          { id: 4, ts: '2026-12-01T07:00:00Z', type: 'linked', data: { code_repo: 'hackathon/demo', code_branch: 'main' } },
        ],
      }),
    });
    await waitLoaded();
    const items = within(screen.getByRole('region', { name: 'Eventi del progetto' })).getAllByRole('listitem');
    expect(items.map((i) => i.querySelector('span')?.textContent)).toEqual([
      'File brief.md salvato (abcdef1) (tu)',
      'Fase: Bozza → Ricerca (l\'agente)',
      'Repository di codice: hackathon/demo (main)',
      'Progetto creato',
    ]);
  });
});

const item = (key: string, status: ProjectItem['status'], extra: Partial<ProjectItem> = {}): ProjectItem => ({
  id: `pi_${key}`,
  key,
  title: `Lavoro ${key}`,
  request: `Fai ${key}`,
  executor: 'local',
  repo: null,
  mode: 'act',
  depends_on: [],
  status,
  reason: null,
  task_id: null,
  ...extra,
});
const planRegion = () => within(screen.getByRole('region', { name: 'Piano dei lavori' }));
const planItem = (key: string) => within(screen.getByTestId(`plan-item-${key}`));
const confirmDialog = async () => within(await screen.findByRole('alertdialog'));

describe('ProjectPage: piano', () => {
  const PLAN = [
    item('cerca', 'done', { task_id: 't1' }),
    item('sito', 'failed', { executor: 'claude', repo: 'hackathon/demo', depends_on: ['cerca'], reason: 'Limite di lavori di oggi raggiunto', task_id: 't2' }),
    item('testo', 'planned', { depends_on: ['cerca', 'sito'], mode: 'ask' }),
  ];

  it('elenca i lavori nell\'ordine con titolo, esecutore, dipendenze, stato e motivo del fallimento', async () => {
    setup({ project: detail({ phase: 'running', items: PLAN, tasks: [task('t1', 'completed'), task('t2', 'failed')] }) });
    await waitLoaded();
    const rows = planRegion().getAllByRole('listitem');
    expect(rows.map((r) => r.getAttribute('data-testid'))).toEqual(['plan-item-cerca', 'plan-item-sito', 'plan-item-testo']);
    expect(planItem('cerca').getByText('Lavoro cerca')).toBeTruthy();
    expect(planItem('cerca').getByTestId('item-status').textContent).toBe('Fatto');
    expect(planItem('cerca').getByTestId('item-executor').textContent).toBe('Agente locale');
    expect(planItem('sito').getByTestId('item-executor').textContent).toBe('Claude Code · hackathon/demo');
    expect(planItem('sito').getByTestId('item-status').textContent).toBe('Non riuscito');
    expect(planItem('sito').getByText('Dopo:').textContent).toContain('cerca');
    expect(planItem('sito').getByRole('note').textContent).toBe('Motivo: Limite di lavori di oggi raggiunto');
    expect(planItem('testo').getByTestId('item-status').textContent).toBe('In attesa');
    expect(planItem('testo').getByTestId('item-executor').textContent).toBe('Agente locale · ask');
    expect(planItem('testo').getByText('Dopo:').textContent).toContain('cerca, sito');
    expect(planItem('cerca').queryByText('Dopo:')).toBeNull();
  });

  it('senza lavori c\'è il testo che manda alla conversazione del progetto', async () => {
    setup({ project: detail({ phase: 'plan' }) });
    await waitLoaded();
    expect(planRegion().getByText("Nessun lavoro nel piano: chiedi all'agente, nella conversazione del progetto, di scriverlo con project_set_plan.")).toBeTruthy();
    expect(planRegion().queryByRole('list')).toBeNull();
  });

  it('"Riprova" chiama retry del lavoro e rilegge il progetto', async () => {
    let status: ProjectItem['status'] = 'failed';
    const { requests } = setup({
      project: () => detail({ phase: 'running', items: [item('sito', status, { reason: 'x' })] }),
      extra: { 'POST /v1/projects/casa/items/pi_sito/retry': () => ((status = 'planned'), jsonResponse(detail())) },
    });
    await waitLoaded();
    fireEvent.click(planItem('sito').getByRole('button', { name: 'Riprova' }));
    await waitFor(() => expect(reqs(requests, 'POST', '/v1/projects/casa/items/pi_sito/retry')).toHaveLength(1));
    await waitFor(() => expect(planItem('sito').getByTestId('item-status').textContent).toBe('In attesa'));
    expect(planItem('sito').queryByRole('button', { name: 'Riprova' })).toBeNull();
  });

  it('le azioni seguono lo stato: Riprova e Salta per fallito e annullato, solo Salta per in attesa, niente per gli altri', async () => {
    setup({
      project: detail({ phase: 'running', items: [item('a', 'failed'), item('b', 'canceled'), item('c', 'planned'), item('d', 'running'), item('e', 'done'), item('f', 'skipped')] }),
    });
    await waitLoaded();
    const names = (k: string) => planItem(k).queryAllByRole('button').map((b) => b.textContent?.trim());
    expect(names('a')).toEqual(['Riprova', 'Salta']);
    expect(names('b')).toEqual(['Riprova', 'Salta']);
    expect(names('c')).toEqual(['Salta']);
    expect(names('d')).toEqual([]);
    expect(names('e')).toEqual([]);
    expect(names('f')).toEqual([]);
  });

  it('nella fase "Verifica" si può ancora riprovare; prima dell\'esecuzione non ci sono azioni', async () => {
    setup({ project: detail({ phase: 'verify', items: [item('a', 'failed')] }) });
    await waitLoaded();
    expect(planItem('a').getByRole('button', { name: 'Riprova' })).toBeTruthy();
    cleanup();
    setup({ project: detail({ phase: 'plan', items: [item('a', 'planned'), item('b', 'failed')] }) });
    await waitLoaded();
    expect(within(screen.getByRole('region', { name: 'Piano dei lavori' })).queryAllByRole('button')).toHaveLength(0);
  });

  it('un lavoro il cui task aspetta un\'approvazione è "In attesa di conferma" e rimanda alla conversazione del progetto (T-6)', async () => {
    const { requests } = setup({
      project: detail({
        phase: 'running',
        items: [item('sito', 'running', { task_id: 't1' }), item('testo', 'running', { task_id: 't2' }), item('dopo', 'planned', { depends_on: ['sito'] })],
        tasks: [task('t1', 'input_required'), task('t2', 'working')],
      }),
      extra: { 'POST /v1/projects/casa/thread': () => jsonResponse({ thread_id: 'th_casa' }) },
    });
    await waitLoaded();
    expect(planItem('sito').getByTestId('item-status').textContent).toBe('In attesa di conferma');
    expect(planItem('sito').getByRole('note').textContent).toContain('nella conversazione del progetto');
    expect(planItem('testo').getByTestId('item-status').textContent).toBe('In corso');
    expect(planItem('testo').queryByRole('button', { name: 'Apri la conversazione del progetto' })).toBeNull();
    fireEvent.click(planItem('sito').getByRole('button', { name: 'Apri la conversazione del progetto' }));
    await waitFor(() => expect(window.location.pathname).toBe('/c/th_casa'));
    expect(reqs(requests, 'POST', '/v1/projects/casa/thread')).toHaveLength(1);
  });

  it('"Salta" chiede conferma; annullando non chiama il backend', async () => {
    const { requests } = setup({ project: detail({ phase: 'running', items: [item('sito', 'failed')] }) });
    await waitLoaded();
    fireEvent.click(planItem('sito').getByRole('button', { name: 'Salta' }));
    expect((await confirmDialog()).getByText(/Salto "Lavoro sito"/)).toBeTruthy();
    fireEvent.click((await confirmDialog()).getByRole('button', { name: 'Annulla' }));
    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull());
    expect(reqs(requests, 'POST', '/v1/projects/casa/items/pi_sito/skip')).toHaveLength(0);
  });

  it('confermando "Salta" chiama skip del lavoro', async () => {
    const { requests } = setup({
      project: detail({ phase: 'running', items: [item('sito', 'failed')] }),
      extra: { 'POST /v1/projects/casa/items/pi_sito/skip': () => jsonResponse(detail()) },
    });
    await waitLoaded();
    fireEvent.click(planItem('sito').getByRole('button', { name: 'Salta' }));
    fireEvent.click((await confirmDialog()).getByRole('button', { name: 'Salta' }));
    await waitFor(() => expect(reqs(requests, 'POST', '/v1/projects/casa/items/pi_sito/skip')).toHaveLength(1));
  });

  it('"Vai al task" porta alla riga del task nell\'elenco dei lavori del progetto, se c\'è', async () => {
    const scroll = vi.fn();
    Element.prototype.scrollIntoView = scroll;
    setup({ project: detail({ phase: 'running', items: [item('a', 'running', { task_id: 't1' }), item('b', 'done', { task_id: 'sparito' })], tasks: [task('t1', 'working')] }) });
    await waitLoaded();
    expect(planItem('b').queryByRole('button', { name: 'Vai al task' })).toBeNull();
    fireEvent.click(planItem('a').getByRole('button', { name: 'Vai al task' }));
    expect(scroll).toHaveBeenCalledTimes(1);
    expect(scroll.mock.instances[0]).toBe(document.getElementById('task-t1'));
  });

  it.each([
    ['not_running', 'Il progetto non è in esecuzione'],
    ['plan_locked', 'Il piano è chiuso'],
  ])('l\'errore %s del retry ha un messaggio italiano', async (code, text) => {
    setup({
      project: detail({ phase: 'running', items: [item('sito', 'failed')] }),
      extra: { 'POST /v1/projects/casa/items/pi_sito/retry': () => err(code) },
    });
    await waitLoaded();
    fireEvent.click(planItem('sito').getByRole('button', { name: 'Riprova' }));
    expect((await screen.findByRole('alert')).textContent).toContain(text);
  });
});

describe('ProjectPage: approvazione del piano', () => {
  const PLAN2 = [item('a', 'planned'), item('b', 'planned', { executor: 'claude', repo: 'hackathon/demo', depends_on: ['a'] })];
  const phaseClick = () => fireEvent.click(within(screen.getByRole('region', { name: 'Fasi' })).getByRole('button', { name: 'Approva il piano' }));

  it('la finestra riassume i lavori, avvisa delle uscite private e dei segreti; il pulsante è "Approva e avvia"', async () => {
    const { requests } = setup({ project: detail({ phase: 'plan', items: PLAN2 }), check: { items: 2, external: 1, exits_above_internal: 1, secrets: 2 } });
    await waitLoaded();
    phaseClick();
    const dialog = await confirmDialog();
    expect(reqs(requests, 'GET', '/v1/projects/casa/approve-check')).toHaveLength(1);
    const text = (await screen.findByRole('alertdialog')).textContent ?? '';
    expect(text).toContain('Ha 2 lavori, 1 esterno');
    expect(text).toContain('1 lavoro esterno riceverà testo di livello privato.');
    expect(text).toContain('2 lavori contengono un segreto e non partiranno.');
    expect(dialog.getByRole('button', { name: 'Approva e avvia' })).toBeTruthy();
  });

  it('senza uscite né segreti la finestra non avverte di niente; i plurali seguono il numero', async () => {
    setup({ project: detail({ phase: 'plan', items: PLAN2 }), check: { items: 2, external: 0, exits_above_internal: 0, secrets: 0 } });
    await waitLoaded();
    phaseClick();
    const text = (await screen.findByRole('alertdialog')).textContent ?? '';
    expect(text).toContain('nessuno esterno');
    expect(text).not.toContain('livello privato');
    expect(text).not.toContain('segreto');
    cleanup();
    setup({ project: detail({ phase: 'plan', items: PLAN2 }), check: { items: 2, external: 2, exits_above_internal: 2, secrets: 1 } });
    await waitLoaded();
    phaseClick();
    const text2 = (await screen.findByRole('alertdialog')).textContent ?? '';
    expect(text2).toContain('2 lavori esterni riceveranno testo di livello privato.');
    expect(text2).toContain('1 lavoro contiene un segreto e non partirà.');
  });

  it('senza lavori il pulsante di conferma è "Approva"', async () => {
    setup({ project: detail({ phase: 'plan' }), check: { items: 0, external: 0, exits_above_internal: 0, secrets: 0 } });
    await waitLoaded();
    phaseClick();
    const dialog = await confirmDialog();
    expect(dialog.getByRole('button', { name: 'Approva' })).toBeTruthy();
    expect(dialog.queryByRole('button', { name: 'Approva e avvia' })).toBeNull();
  });

  it('confermare chiama /approve; annullare no', async () => {
    const { requests } = setup({ project: detail({ phase: 'plan', items: PLAN2 }), approve: () => jsonResponse(detail({ phase: 'running', items: PLAN2 })) });
    await waitLoaded();
    phaseClick();
    fireEvent.click((await confirmDialog()).getByRole('button', { name: 'Annulla' }));
    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull());
    expect(reqs(requests, 'POST', '/v1/projects/casa/approve')).toHaveLength(0);
    phaseClick();
    fireEvent.click((await confirmDialog()).getByRole('button', { name: 'Approva e avvia' }));
    await waitFor(() => expect(reqs(requests, 'POST', '/v1/projects/casa/approve')).toHaveLength(1));
    expect(reqs(requests, 'PATCH', '/v1/projects/casa')).toHaveLength(0);
  });

  it('se il controllo delle uscite non risponde non si approva alla cieca', async () => {
    const { requests } = setup({ project: detail({ phase: 'plan', items: PLAN2 }), check: () => err('runner_unreachable', {}, 502) });
    await waitLoaded();
    phaseClick();
    expect((await screen.findByRole('alert')).textContent).toContain('Il runner non risponde');
    expect(screen.queryByRole('alertdialog')).toBeNull();
    expect(reqs(requests, 'POST', '/v1/projects/casa/approve')).toHaveLength(0);
  });

  it('da "Approvato" con dei lavori "Avvia il piano" passa da /approve (PATCH darebbe use_approve); senza lavori è spento', async () => {
    const { requests } = setup({ project: detail({ phase: 'approved', items: PLAN2 }), approve: () => jsonResponse(detail({ phase: 'running', items: PLAN2 })) });
    await waitLoaded();
    fireEvent.click(within(screen.getByRole('region', { name: 'Fasi' })).getByRole('button', { name: 'Avvia il piano' }));
    fireEvent.click((await confirmDialog()).getByRole('button', { name: 'Approva e avvia' }));
    await waitFor(() => expect(reqs(requests, 'POST', '/v1/projects/casa/approve')).toHaveLength(1));
    expect(reqs(requests, 'PATCH', '/v1/projects/casa')).toHaveLength(0);
    cleanup();
    setup({ project: detail({ phase: 'approved' }) });
    await waitLoaded();
    expect((within(screen.getByRole('region', { name: 'Fasi' })).getByRole('button', { name: 'Avvia il piano' }) as HTMLButtonElement).disabled).toBe(true);
  });
});

describe('ProjectPage: ferma e conversazione', () => {
  const RUNNING = detail({ phase: 'running', items: [item('a', 'running')] });

  it('"Ferma l\'esecuzione" c\'è solo in esecuzione, chiede conferma e chiama /stop', async () => {
    let phase: ProjectPhase = 'running';
    const { requests } = setup({
      project: () => detail({ phase }),
      extra: { 'POST /v1/projects/casa/stop': () => ((phase = 'approved'), jsonResponse(detail({ phase }))) },
    });
    await waitLoaded();
    fireEvent.click(screen.getByRole('button', { name: "Ferma l'esecuzione" }));
    fireEvent.click((await confirmDialog()).getByRole('button', { name: 'Annulla' }));
    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull());
    expect(reqs(requests, 'POST', '/v1/projects/casa/stop')).toHaveLength(0);
    fireEvent.click(screen.getByRole('button', { name: "Ferma l'esecuzione" }));
    fireEvent.click((await confirmDialog()).getByRole('button', { name: 'Ferma' }));
    await waitFor(() => expect(reqs(requests, 'POST', '/v1/projects/casa/stop')).toHaveLength(1));
    await waitFor(() => expect(screen.queryByRole('button', { name: "Ferma l'esecuzione" })).toBeNull());
  });

  it.each<ProjectPhase>(['plan', 'approved', 'verify'])('nella fase %s non c\'è "Ferma l\'esecuzione"', async (phase) => {
    setup({ project: detail({ phase }) });
    await waitLoaded();
    expect(screen.queryByRole('button', { name: "Ferma l'esecuzione" })).toBeNull();
  });

  it('"Conversazione del progetto" crea o apre la conversazione e va alla chat', async () => {
    const { requests } = setup({ project: RUNNING, extra: { 'POST /v1/projects/casa/thread': () => jsonResponse({ thread_id: 'th_casa' }) } });
    await waitLoaded();
    fireEvent.click(screen.getByRole('button', { name: 'Conversazione del progetto' }));
    await waitFor(() => expect(window.location.pathname).toBe('/c/th_casa'));
    expect(reqs(requests, 'POST', '/v1/projects/casa/thread')).toHaveLength(1);
  });

  it('se la conversazione non si apre resta sulla pagina con il motivo', async () => {
    setup({ project: RUNNING, extra: { 'POST /v1/projects/casa/thread': () => err('runner_unreachable', {}, 502) } });
    await waitLoaded();
    fireEvent.click(screen.getByRole('button', { name: 'Conversazione del progetto' }));
    expect((await screen.findByRole('alert')).textContent).toContain('Il runner non risponde');
    expect(window.location.pathname).toBe('/');
  });
});
