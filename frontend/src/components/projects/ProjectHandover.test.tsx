// Il progetto che passa di mano (T7.1): chi ha il lavoro, "Continua con un agente", la scheda, i rami, l'eliminazione.
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ExecutorCliInfo } from '../../api/executors';
import type { ProjectCard, ProjectDetail, ProjectFile } from '../../api/projects';
import type { TaskSummary } from '../../api/tasks';
import { jsonResponse, mockBackend, type RecordedRequest } from '../../test/backend';
import { ProjectPage } from './ProjectPage';

const cli = (id: string, name: string): ExecutorCliInfo => ({ id, name, enabled: true, available: true, running: 0, today: 0, commands: true, local: false, resume: false });
const CLIS = [cli('alfa', 'Alfa Code'), cli('beta', 'Beta'), { ...cli('casa', 'In casa'), local: true }];
const MODELS = {
  models: [
    { name: 'big-32b', context: 131072, loaded: true, configured: false },
    { name: 'base-70b', context: 65536, loaded: false, configured: true },
  ],
  default: 'big-32b',
  in_use: 'big-32b',
  reason: null,
};

const branch = (name: string, ahead: number, behind: number) => ({ name, sha: 'abc1234', date: '2026-12-20T10:00:00+01:00', subject: `Lavoro su ${name}`, ahead, behind });
const BRANCHES = { repo: 'progetti/sito', default: 'dev', fetched: true, fetch_error: null, branches: [branch('wip/studio/notifiche', 2, 1), branch('agent/j9', 1, 0)] };

const CARD_TEXT = '---\nrepo: progetti/sito\nbranch: wip/studio/notifiche\nholder: \n---\n# Sito\n\n## Stato\n\nMancano le notifiche.\n';
const card = (extra: Partial<ProjectCard> = {}): ProjectCard => ({
  holder: '',
  since: null,
  branch: 'wip/studio/notifiche',
  repo: 'progetti/sito',
  updated: '2026-12-20T10:00:00+01:00',
  updated_by: 'studio',
  text: CARD_TEXT,
  ...extra,
});

const FILES: ProjectFile[] = [{ path: 'scheda.md', size: 90, etag: 'e1' }];

const detail = (extra: Partial<ProjectDetail> = {}): ProjectDetail => ({
  slug: 'sito',
  title: 'Sito',
  phase: 'draft',
  code_repo: 'progetti/sito',
  code_branch: 'dev',
  thread_id: null,
  created_at: '2026-11-30T10:00:00Z',
  updated_at: '2026-12-01T09:30:00Z',
  items: [],
  files: FILES,
  files_error: null,
  tasks: [],
  events: [],
  card: card(),
  ...extra,
});

const err = (code: string, extra: Record<string, unknown> = {}, status = 409) => jsonResponse({ detail: { code, message: 'testo del backend', ...extra } }, status);

interface Opts {
  project?: ProjectDetail | (() => ProjectDetail);
  ready?: boolean;
  branches?: () => Response | Promise<Response>;
  approved?: string[];
  go?: (r: RecordedRequest) => Response;
  remove?: () => Response;
  put?: (r: RecordedRequest) => Response;
  content?: () => { content: string; etag: string };
}

function setup(opts: Opts = {}) {
  const current = () => (typeof opts.project === 'function' ? opts.project() : opts.project ?? detail());
  const backend = mockBackend({
    'GET /v1/projects/sito': () => jsonResponse(current()),
    'GET /v1/projects': () => jsonResponse({ available: true, reason: null, repo: null, projects: [] }),
    'DELETE /v1/projects/sito': opts.remove ?? (() => jsonResponse({ slug: 'sito', commit: 'abc', pushed: true, push_error: null })),
    'POST /v1/projects/sito/continue': opts.go ?? (() => jsonResponse({ task_id: 'n', thread_id: 't', status: 'submitted' } as TaskSummary, 201)),
    'GET /v1/projects/sito/files/scheda.md': () => {
      const c = opts.content?.() ?? { content: CARD_TEXT, etag: 'e1' };
      return jsonResponse({ path: 'scheda.md', size: c.content.length, ...c });
    },
    'PUT /v1/projects/sito/files/scheda.md': opts.put ?? (() => jsonResponse({ path: 'scheda.md', etag: 'e2', commit: 'abc', created: true, pushed: true, push_error: null })),
    'GET /v1/executors': () => jsonResponse({ ready: opts.ready ?? true, clis: CLIS, limits: {}, runner: { reachable: true, error: null } }),
    'GET /v1/executors/repos': () => jsonResponse({ repos: [{ path: 'progetti/sito', branch: 'dev', kind: 'own' }] }),
    'GET /v1/executors/branches': opts.branches ?? (() => jsonResponse(BRANCHES)),
    'GET /v1/executors/models': () => jsonResponse(MODELS),
    'GET /v1/settings/executors': () => jsonResponse({ approved_repos: { value: opts.approved ?? [], source: 'default' } }),
  });
  render(<ProjectPage slug="sito" />);
  return backend;
}

const sent = (requests: RecordedRequest[], method: string, path: string) => requests.filter((r) => r.method === method && r.path === path);
const continues = (requests: RecordedRequest[]) => sent(requests, 'POST', '/v1/projects/sito/continue');
const status = async () => within(await screen.findByRole('region', { name: 'Stato del lavoro' }));
const dialog = () => within(screen.getByRole('dialog', { name: 'Continua con un agente' }));
const branchSelect = () => dialog().getByLabelText('Parti da') as HTMLSelectElement;
const startButton = () => dialog().getByRole('button', { name: 'Avvia' }) as HTMLButtonElement;
const cardRegion = () => within(screen.getByRole('region', { name: 'Scheda' }));

async function openDialog() {
  fireEvent.click(await screen.findByRole('button', { name: 'Continua con un agente' }));
}
/** Aspetta che i rami siano arrivati anche nella finestra. */
const branchesLoaded = () => dialog().findByRole('option', { name: 'agent/j9 (1 commit avanti)' });

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  localStorage.clear();
  window.history.replaceState(null, '', '/');
});

describe('ProjectPage: chi ha il lavoro', () => {
  it('libero, con il ramo della scheda e chi l\'ha aggiornata', async () => {
    setup();
    const s = await status();
    expect(s.getByText('Il lavoro è libero')).toBeTruthy();
    expect(s.getByText('wip/studio/notifiche')).toBeTruthy();
    expect(s.getByText(/Scheda aggiornata il .* da studio/)).toBeTruthy();
  });

  it('in mano a un agente sul server, o a una macchina', async () => {
    setup({ project: detail({ card: card({ holder: 'server', since: '2026-12-20T10:00:00+01:00', updated_by: 'server' }) }) });
    const s = await status();
    expect(s.getByText('Ha il lavoro un agente sul server').textContent).toContain('dal 20/12/26');
    expect(s.getByText(/da un agente sul server/)).toBeTruthy();
    cleanup();
    setup({ project: detail({ card: card({ holder: 'studio' }) }) });
    expect((await status()).getByText('Ha il lavoro studio')).toBeTruthy();
  });

  it('senza scheda vale il ramo collegato; con il runner spento non si sa', async () => {
    setup({ project: detail({ card: null, files: [] }) });
    const s = await status();
    expect(s.getByText('Il lavoro è libero')).toBeTruthy();
    expect(s.getByText('dev')).toBeTruthy();
    cleanup();
    setup({ project: detail({ card: null, files: null, files_error: 'spento' }) });
    expect((await status()).getByText(/Non so chi ha il lavoro/)).toBeTruthy();
  });

  it('senza repository di codice il pulsante è spento e dice perché', async () => {
    setup({ project: detail({ code_repo: null, code_branch: null, card: null }) });
    const button = (await screen.findByRole('button', { name: 'Continua con un agente' })) as HTMLButtonElement;
    expect(button.disabled).toBe(true);
    expect(document.getElementById(button.getAttribute('aria-describedby')!)!.textContent).toBe('Prima collega un repository di codice.');
    expect(screen.queryByRole('region', { name: 'Rami del repository' })).toBeNull();
  });

  it('senza agenti esterni pronti non c\'è né il pulsante né l\'elenco dei rami', async () => {
    const { requests } = setup({ ready: false });
    await status();
    await waitFor(() => expect(sent(requests, 'GET', '/v1/executors')).toHaveLength(1));
    expect(screen.queryByRole('button', { name: 'Continua con un agente' })).toBeNull();
    expect(screen.queryByRole('region', { name: 'Rami del repository' })).toBeNull();
    expect(sent(requests, 'GET', '/v1/executors/branches')).toHaveLength(0);
  });

  it('mentre un agente ha il lavoro il progetto si rilegge da solo', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let holder = 'server';
    const { requests } = setup({ project: () => detail({ card: card({ holder }) }) });
    const s = await status();
    holder = '';
    await vi.advanceTimersByTimeAsync(5000);
    expect(await s.findByText('Il lavoro è libero')).toBeTruthy();
    const reads = sent(requests, 'GET', '/v1/projects/sito').length;
    await vi.advanceTimersByTimeAsync(15000);
    expect(sent(requests, 'GET', '/v1/projects/sito')).toHaveLength(reads);
  });
});

describe('ProjectPage: continua con un agente', () => {
  it('due tocchi: la finestra è già compilata, il secondo avvia', async () => {
    localStorage.setItem('externalTask.lastCli', 'beta');
    const { requests } = setup();
    await openDialog();
    await branchesLoaded();
    expect((dialog().getByLabelText('Agente') as HTMLSelectElement).value).toBe('beta');
    expect((dialog().getByLabelText('Richiesta') as HTMLTextAreaElement).value).toBe('Continua dai prossimi passi della scheda.');
    expect(branchSelect().value).toBe('wip/studio/notifiche');
    expect(document.activeElement).toBe(startButton());
    fireEvent.click(startButton());
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(continues(requests)[0].body).toEqual({ cli: 'beta', request: 'Continua dai prossimi passi della scheda.', base_ref: 'wip/studio/notifiche' });
    expect(screen.getByText('Lavoro avviato: lo trovi fra i lavori del progetto.')).toBeTruthy();
    await waitFor(() => expect(sent(requests, 'GET', '/v1/projects/sito')).toHaveLength(2));
  });

  it('con una CLI in casa si sceglie il modello; con un\'altra il campo non c\'è', async () => {
    const { requests } = setup();
    await openDialog();
    await branchesLoaded();
    expect(dialog().queryByLabelText('Modello')).toBeNull();
    fireEvent.change(dialog().getByLabelText('Agente'), { target: { value: 'casa' } });
    await dialog().findByRole('option', { name: 'base-70b · 64K' });
    fireEvent.change(dialog().getByLabelText('Modello'), { target: { value: 'base-70b' } });
    expect(dialog().getByText('Caricarlo scarica quello in uso: circa un minuto.')).toBeTruthy();
    fireEvent.click(startButton());
    await waitFor(() => expect(continues(requests)).toHaveLength(1));
    expect(continues(requests)[0].body).toMatchObject({ cli: 'casa', model: 'base-70b' });
  });

  it('un ramo della scheda che il remoto non ha più lascia il posto a quello del progetto', async () => {
    const { requests } = setup({ project: detail({ card: card({ branch: 'wip/studio/sparito' }) }) });
    await openDialog();
    await branchesLoaded();
    expect(branchSelect().value).toBe('dev');
    fireEvent.click(startButton());
    await waitFor(() => expect(continues(requests)).toHaveLength(1));
    expect(continues(requests)[0].body.base_ref).toBe('dev');
  });

  it('un ramo della scheda che qui non si può controllare si mostra e lo decide il backend', async () => {
    const { requests } = setup({ project: detail({ card: card({ branch: 'feature/altro' }) }) });
    await openDialog();
    await branchesLoaded();
    expect(branchSelect().value).toBe('feature/altro');
    fireEvent.click(startButton());
    await waitFor(() => expect(continues(requests)).toHaveLength(1));
    expect(continues(requests)[0].body.base_ref).toBeUndefined();
  });

  it('si avvia anche mentre i rami si caricano, senza indovinare il ramo', async () => {
    const { requests } = setup({ branches: () => new Promise<Response>(() => {}) });
    await openDialog();
    expect(dialog().getByText('Carico i rami...')).toBeTruthy();
    expect(branchSelect().value).toBe('wip/studio/notifiche');
    fireEvent.click(startButton());
    await waitFor(() => expect(continues(requests)).toHaveLength(1));
    expect(continues(requests)[0].body.base_ref).toBeUndefined();
  });

  it('il ramo scelto e la pubblicazione partono con la richiesta', async () => {
    const { requests } = setup();
    await openDialog();
    await branchesLoaded();
    fireEvent.change(branchSelect(), { target: { value: 'agent/j9' } });
    fireEvent.change(dialog().getByLabelText('Richiesta'), { target: { value: '  Aggiungi i test  ' } });
    fireEvent.click(dialog().getByLabelText('Pubblica il ramo alla fine'));
    fireEvent.click(startButton());
    await waitFor(() => expect(continues(requests)).toHaveLength(1));
    expect(continues(requests)[0].body).toEqual({ cli: 'alfa', request: 'Aggiungi i test', base_ref: 'agent/j9', publish: true });
    expect(localStorage.getItem('externalTask.lastCli')).toBe('alfa');
  });

  it('per un repository approvato la pubblicazione è una frase', async () => {
    setup({ approved: ['progetti/sito'] });
    await openDialog();
    expect(await dialog().findByText('Si pubblica da solo: il repository è fra quelli approvati.')).toBeTruthy();
    expect(dialog().queryByLabelText('Pubblica il ramo alla fine')).toBeNull();
  });

  it('da un ramo dell\'elenco la finestra si apre su quel ramo', async () => {
    const { requests } = setup();
    fireEvent.click(await screen.findByRole('button', { name: 'Continua da agent/j9' }));
    expect(branchSelect().value).toBe('agent/j9');
    fireEvent.click(startButton());
    await waitFor(() => expect(continues(requests)).toHaveLength(1));
    expect(continues(requests)[0].body.base_ref).toBe('agent/j9');
  });

  it('uscita dei dati e doppio lavoro si confermano', async () => {
    const { requests } = setup({
      go: (r) =>
        !r.body.allow_exit
          ? err('flow_denied', { can_override: true, message: 'Ci sono dati interni.' })
          : !r.body.allow_double
            ? err('already_working', { can_override: true })
            : jsonResponse({ task_id: 'n' }, 201),
    });
    await openDialog();
    fireEvent.click(startButton());
    fireEvent.click(await screen.findByRole('button', { name: 'Invia lo stesso' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Avvia lo stesso' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(continues(requests)[2].body).toMatchObject({ allow_exit: true, allow_double: true });
  });

  it('gli errori stanno nella finestra, in italiano, vicino al controllo', async () => {
    let code = 'bad_base_ref';
    setup({ go: () => err(code, {}, code === 'bad_base_ref' ? 422 : 409) });
    await openDialog();
    fireEvent.click(startButton());
    const alert = await dialog().findByRole('alert');
    expect(alert.textContent).toBe('Il ramo di partenza non si trova: scegline un altro.');
    expect(alert.parentElement!.contains(branchSelect())).toBe(true);
    code = 'no_code_repo';
    fireEvent.click(startButton());
    await waitFor(() => expect(dialog().getByRole('alert').textContent).toContain('non ha un repository di codice'));
  });

  it('Esc e "Annulla" chiudono senza avviare niente', async () => {
    const { requests } = setup();
    await openDialog();
    fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).toBeNull();
    await openDialog();
    fireEvent.click(dialog().getByRole('button', { name: 'Annulla' }));
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(continues(requests)).toHaveLength(0);
  });
});

describe('ProjectPage: rami', () => {
  it('elenca i rami con data e distanza dal ramo principale, e si aggiorna', async () => {
    const { requests } = setup();
    const region = within(await screen.findByRole('region', { name: 'Rami del repository' }));
    const items = await region.findAllByRole('listitem');
    expect(items).toHaveLength(2);
    expect(items[0].textContent).toContain('wip/studio/notifiche');
    expect(items[0].textContent).toContain('20 dic 2026 · rispetto a dev: 2 commit avanti, 1 indietro');
    fireEvent.click(region.getByRole('button', { name: 'Aggiorna i rami' }));
    await waitFor(() => expect(sent(requests, 'GET', '/v1/executors/branches')).toHaveLength(2));
  });

  it('quando la scheda passa su un ramo nuovo l\'elenco si rilegge e la finestra propone quello', async () => {
    let name = 'wip/studio/notifiche';
    const fresh = () => jsonResponse({ ...BRANCHES, branches: [...BRANCHES.branches, ...(name === 'agent/j10' ? [branch('agent/j10', 3, 0)] : [])] });
    const { requests } = setup({ project: () => detail({ card: card({ branch: name }) }), branches: fresh });
    await openDialog();
    await branchesLoaded();
    name = 'agent/j10';
    fireEvent.click(startButton());
    await waitFor(() => expect(sent(requests, 'GET', '/v1/executors/branches')).toHaveLength(2));
    await openDialog();
    await dialog().findByRole('option', { name: 'agent/j10 (3 commit avanti)' });
    expect(branchSelect().value).toBe('agent/j10');
  });

  it('dice quando non ce ne sono e quando l\'elenco non arriva', async () => {
    setup({ branches: () => jsonResponse({ ...BRANCHES, branches: [] }) });
    expect(await screen.findByText('Nessun ramo di lavoro sul remoto.')).toBeTruthy();
    cleanup();
    setup({ branches: () => err('runner_unreachable', {}, 502) });
    const region = within(await screen.findByRole('region', { name: 'Rami del repository' }));
    expect((await region.findByRole('alert')).textContent).toContain('Il runner non risponde');
  });
});

describe('ProjectPage: scheda', () => {
  it('si legge senza la testata e si modifica tutta, con l\'etag', async () => {
    const { requests } = setup();
    await screen.findByRole('region', { name: 'Scheda' });
    expect(await cardRegion().findByText('Mancano le notifiche.')).toBeTruthy();
    expect(cardRegion().queryByText(/holder/)).toBeNull();
    fireEvent.click(cardRegion().getByRole('button', { name: 'Modifica' }));
    const text = cardRegion().getByLabelText('Contenuto') as HTMLTextAreaElement;
    expect(text.value).toBe(CARD_TEXT);
    fireEvent.change(text, { target: { value: `${CARD_TEXT}\nAltro.` } });
    fireEvent.click(cardRegion().getByRole('button', { name: 'Salva' }));
    await waitFor(() => expect(sent(requests, 'PUT', '/v1/projects/sito/files/scheda.md')).toHaveLength(1));
    expect(sent(requests, 'PUT', '/v1/projects/sito/files/scheda.md')[0].body).toEqual({ content: `${CARD_TEXT}\nAltro.`, etag: 'e1' });
  });

  it('"Crea la scheda" scrive il modello con testata e sezioni', async () => {
    let files: ProjectFile[] = [];
    const { requests } = setup({
      project: () => detail({ card: null, files }),
      put: () => ((files = [{ path: 'scheda.md', size: 1, etag: 'e2' }]), jsonResponse({ path: 'scheda.md', etag: 'e2', commit: 'abc', created: true, pushed: true, push_error: null })),
    });
    fireEvent.click(await screen.findByRole('button', { name: 'Crea la scheda' }));
    await cardRegion().findByRole('button', { name: 'Modifica' });
    expect(sent(requests, 'PUT', '/v1/projects/sito/files/scheda.md')[0].body).toEqual({
      content:
        '---\nrepo: progetti/sito\nbranch: dev\nholder: \n---\n# Sito\n\n## Obiettivo\n\n## Stato\n\n## Prossimi passi\n\n## Decisioni\n\n## Verifica\n\n## Trappole\n\n## Storia\n',
      etag: null,
    });
    // Ciò che si è appena scritto non si rilegge
    await waitFor(() => expect(sent(requests, 'GET', '/v1/projects/sito')).toHaveLength(2));
    expect(sent(requests, 'GET', '/v1/projects/sito/files/scheda.md')).toHaveLength(0);
    expect(cardRegion().queryByRole('button', { name: 'Crea la scheda' })).toBeNull();
  });

  it('una scheda che non si riesce a creare dice perché accanto al pulsante', async () => {
    setup({ project: detail({ card: null, files: [] }), put: () => err('projects_diverged') });
    fireEvent.click(await screen.findByRole('button', { name: 'Crea la scheda' }));
    expect((await cardRegion().findByRole('alert')).textContent).toContain('non è allineato al remoto');
  });

  it('si rilegge quando cambia sul runner', async () => {
    let version = 1;
    setup({
      project: () => detail({ files: [{ path: 'scheda.md', size: 1, etag: `e${version}` }] }),
      content: () => ({ content: version === 1 ? 'Prima versione.' : 'Seconda versione.', etag: `e${version}` }),
    });
    await screen.findByRole('region', { name: 'Scheda' });
    expect(await cardRegion().findByText('Prima versione.')).toBeTruthy();
    version = 2;
    // Un avvio rilegge il progetto
    await openDialog();
    fireEvent.click(startButton());
    expect(await cardRegion().findByText('Seconda versione.')).toBeTruthy();
  });
});

describe('ProjectPage: elimina il progetto', () => {
  const remove = async () => fireEvent.click(await screen.findByRole('button', { name: 'Elimina il progetto' }));
  const confirmDialog = () => within(screen.getByRole('alertdialog'));

  it('la conferma dice cosa sparisce e cosa resta; poi torna all\'elenco', async () => {
    const { requests } = setup();
    await remove();
    const text = screen.getByRole('alertdialog').textContent!;
    expect(text).toContain('Spariscono il progetto, la sua cartella');
    expect(text).toContain('Restano la conversazione');
    fireEvent.click(confirmDialog().getByRole('button', { name: 'Elimina' }));
    await waitFor(() => expect(window.location.pathname).toBe('/progetti'));
    expect(sent(requests, 'DELETE', '/v1/projects/sito')).toHaveLength(1);
  });

  it('con "Annulla" non si elimina niente', async () => {
    const { requests } = setup();
    await remove();
    fireEvent.click(confirmDialog().getByRole('button', { name: 'Annulla' }));
    expect(sent(requests, 'DELETE', '/v1/projects/sito')).toHaveLength(0);
  });

  it.each([
    ['items_running', 409, 'Ci sono lavori in corso: fermali prima di eliminare il progetto.'],
    ['runner_unreachable', 502, 'Il runner non risponde: il progetto non è stato eliminato.'],
  ])('%s: messaggio accanto al pulsante', async (code, httpStatus, message) => {
    window.history.replaceState(null, '', '/progetti/sito');
    setup({ remove: () => err(code, {}, httpStatus) });
    await remove();
    fireEvent.click(confirmDialog().getByRole('button', { name: 'Elimina' }));
    expect((await screen.findByRole('alert')).textContent).toBe(message);
    expect(window.location.pathname).toBe('/progetti/sito');
  });
});
