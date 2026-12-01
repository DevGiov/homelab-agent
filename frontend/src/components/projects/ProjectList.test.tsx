import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import type { ProjectSummary } from '../../api/projects';
import { jsonResponse, mockBackend, type RecordedRequest } from '../../test/backend';
import { ProjectList } from './ProjectList';

const project = (slug: string, extra: Partial<ProjectSummary> = {}): ProjectSummary => ({
  slug,
  title: `Titolo ${slug}`,
  phase: 'draft',
  code_repo: null,
  code_branch: null,
  thread_id: null,
  items: { planned: 0, running: 0, done: 0, failed: 0, canceled: 0, skipped: 0 },
  created_at: '2026-11-30T10:00:00Z',
  updated_at: '2026-12-01T09:30:00Z',
  tasks: { total: 0, active: 0 },
  ...extra,
});

const REPOS = { repos: [{ path: 'hackathon/demo', branch: 'main', kind: 'own' }, { path: 'progetti/sito', branch: 'dev', kind: 'own' }] };
const conflict = (code: string, extra: Record<string, unknown> = {}, status = 409) => jsonResponse({ detail: { code, message: 'testo del backend', ...extra } }, status);

function setup(opts: { list?: unknown; create?: (r: RecordedRequest) => Response } = {}) {
  const backend = mockBackend({
    'GET /v1/projects': () => jsonResponse(opts.list ?? { available: true, reason: null, projects: [] }),
    'GET /v1/executors/repos': () => jsonResponse(REPOS),
    'POST /v1/projects': opts.create ?? ((r) => jsonResponse(project(r.body.slug), 201)),
  });
  render(<ProjectList />);
  return backend;
}

const posts = (requests: RecordedRequest[]) => requests.filter((r) => r.method === 'POST' && r.path === '/v1/projects');
const form = () => within(screen.getByRole('form', { name: 'Nuovo progetto' }));
const here = () => window.location.pathname;

async function openForm() {
  fireEvent.click(await screen.findByRole('button', { name: 'Nuovo progetto' }));
  await form().findByRole('option', { name: 'hackathon/demo' });
}
const type = (label: string, value: string) => fireEvent.change(form().getByLabelText(label), { target: { value } });

afterEach(() => {
  cleanup();
  window.history.replaceState(null, '', '/');
});

describe('ProjectList: elenco', () => {
  it('una scheda per progetto: titolo, fase, repository di codice e data', async () => {
    setup({
      list: {
        available: true,
        reason: null,
        projects: [project('casa', { title: 'Casa nuova', phase: 'plan', code_repo: 'hackathon/demo', tasks: { total: 2, active: 1 } }), project('viaggio')],
      },
    });
    const list = await screen.findByRole('list', { name: 'Progetti' });
    const cards = within(list).getAllByRole('listitem');
    expect(cards).toHaveLength(2);
    expect(within(cards[0]).getByRole('link', { name: 'Casa nuova' }).getAttribute('href')).toBe('/progetti/casa');
    expect(within(cards[0]).getByText('Piano')).toBeTruthy();
    expect(within(cards[0]).getByText('hackathon/demo')).toBeTruthy();
    expect(within(cards[0]).getByText(/Aggiornato il .*2026/)).toBeTruthy();
    expect(within(cards[0]).getByText('1 lavoro in corso')).toBeTruthy();
    expect(within(cards[1]).getByText('Bozza')).toBeTruthy();
    expect(within(cards[1]).queryByText(/lavor/)).toBeNull();
  });

  it('il clic sul titolo apre il progetto senza ricaricare la pagina', async () => {
    setup({ list: { available: true, reason: null, projects: [project('casa')] } });
    fireEvent.click(await screen.findByRole('link', { name: 'Titolo casa' }));
    expect(here()).toBe('/progetti/casa');
  });

  it('senza progetti lo dice e propone di crearne uno', async () => {
    setup();
    expect(await screen.findByText(/Nessun progetto/)).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Nuovo progetto' })).toBeTruthy();
  });

  it('non disponibile: rimanda a Impostazioni › Task, le righe restano, il pulsante no', async () => {
    setup({ list: { available: false, reason: 'il runner non ha il repository dei progetti', projects: [project('casa', { title: 'Casa nuova' })] } });
    const notice = await screen.findByRole('status');
    expect(notice.textContent).toContain('Impostazioni › Task');
    expect(notice.textContent).toContain('il runner non ha il repository dei progetti');
    expect(screen.getByRole('link', { name: 'Casa nuova' })).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Nuovo progetto' })).toBeNull();
  });

  it('un errore del caricamento ha un messaggio italiano', async () => {
    mockBackend({ 'GET /v1/projects': () => conflict('runner_unreachable', {}, 502) });
    render(<ProjectList />);
    expect((await screen.findByRole('alert')).textContent).toContain('Il runner non risponde');
  });
});

describe('ProjectList: nuovo progetto', () => {
  it('lo slug è proposto dal titolo e lo segue finché non lo si modifica a mano', async () => {
    setup();
    await openForm();
    type('Titolo', 'Rifacimento del bagno');
    expect((form().getByLabelText('Nome breve') as HTMLInputElement).value).toBe('rifacimento-del-bagno');
    type('Nome breve', 'bagno');
    type('Titolo', 'Rifacimento del bagno grande');
    expect((form().getByLabelText('Nome breve') as HTMLInputElement).value).toBe('bagno');
  });

  it('uno slug che non rispetta la regola tiene spento il pulsante', async () => {
    const { requests } = setup();
    await openForm();
    type('Titolo', 'Casa');
    type('Nome breve', 'Casa Nuova');
    expect((form().getByRole('button', { name: /Crea il progetto/ }) as HTMLButtonElement).disabled).toBe(true);
    expect(form().getByLabelText('Nome breve').getAttribute('aria-invalid')).toBe('true');
    fireEvent.submit(screen.getByRole('form', { name: 'Nuovo progetto' }));
    expect(posts(requests)).toHaveLength(0);
    type('Nome breve', 'casa-nuova');
    expect((form().getByRole('button', { name: /Crea il progetto/ }) as HTMLButtonElement).disabled).toBe(false);
  });

  it('invia titolo, slug, obiettivo e repository col suo ramo, poi apre il progetto', async () => {
    const { requests } = setup();
    await openForm();
    type('Titolo', '  Casa nuova ');
    type('Obiettivo', 'Comprare casa entro giugno');
    type('Repository di codice (facoltativo)', 'progetti/sito');
    fireEvent.click(form().getByRole('button', { name: /Crea il progetto/ }));
    await waitFor(() => expect(here()).toBe('/progetti/casa-nuova'));
    expect(posts(requests)[0].body).toEqual({
      title: 'Casa nuova',
      slug: 'casa-nuova',
      goal: 'Comprare casa entro giugno',
      code_repo: 'progetti/sito',
      code_branch: 'dev',
    });
  });

  it('senza repository non manda code_repo', async () => {
    const { requests } = setup();
    await openForm();
    type('Titolo', 'Casa');
    type('Nome breve', 'casa');
    fireEvent.click(form().getByRole('button', { name: /Crea il progetto/ }));
    await waitFor(() => expect(posts(requests)).toHaveLength(1));
    expect(posts(requests)[0].body).toEqual({ title: 'Casa', slug: 'casa', goal: '' });
  });

  it.each([
    ['project_exists', 409, 'Esiste già un progetto'],
    ['unknown_repo', 422, 'non è tra quelli'],
    ['projects_unavailable', 409, 'non sono disponibili'],
    ['runner_unreachable', 502, 'Il runner non risponde'],
  ])('l\'errore %s ha un messaggio italiano e il modulo resta aperto', async (code, status, text) => {
    setup({ create: () => conflict(code, {}, status as number) });
    await openForm();
    type('Titolo', 'Casa');
    fireEvent.click(form().getByRole('button', { name: /Crea il progetto/ }));
    expect((await screen.findByRole('alert')).textContent).toContain(text);
    expect(screen.getByRole('form', { name: 'Nuovo progetto' })).toBeTruthy();
    expect(here()).toBe('/');
  });

  it('flow_denied con can_override: conferma, poi reinvia con allow_exit', async () => {
    let n = 0;
    const { requests } = setup({
      create: (r) => (n++ === 0 ? conflict('flow_denied', { can_override: true, message: "L'obiettivo contiene dati interni. Scriverli nel repository dei progetti?" }) : jsonResponse(project(r.body.slug), 201)),
    });
    await openForm();
    type('Titolo', 'Casa');
    fireEvent.click(form().getByRole('button', { name: /Crea il progetto/ }));
    const dialog = await screen.findByRole('alertdialog');
    expect(dialog.textContent).toContain('contiene dati interni');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Invia lo stesso' }));
    await waitFor(() => expect(here()).toBe('/progetti/casa'));
    expect(posts(requests).map((r) => r.body.allow_exit)).toEqual([undefined, true]);
  });

  it('flow_denied con can_override: annullando la conferma non reinvia', async () => {
    const { requests } = setup({ create: () => conflict('flow_denied', { can_override: true }) });
    await openForm();
    type('Titolo', 'Casa');
    fireEvent.click(form().getByRole('button', { name: /Crea il progetto/ }));
    fireEvent.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Annulla' }));
    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull());
    expect(posts(requests)).toHaveLength(1);
    expect(here()).toBe('/');
  });

  it('flow_denied senza can_override: solo il messaggio, nessuna conferma', async () => {
    setup({ create: () => conflict('flow_denied', { can_override: false, message: 'Un segreto non esce mai.' }) });
    await openForm();
    type('Titolo', 'Casa');
    fireEvent.click(form().getByRole('button', { name: /Crea il progetto/ }));
    expect((await screen.findByRole('alert')).textContent).toBe('Un segreto non esce mai.');
    expect(screen.queryByRole('alertdialog')).toBeNull();
  });

  it('se l\'elenco dei repository non arriva il modulo funziona lo stesso, senza repository', async () => {
    mockBackend({
      'GET /v1/projects': () => jsonResponse({ available: true, reason: null, projects: [] }),
      'GET /v1/executors/repos': () => conflict('runner_unreachable', {}, 502),
      'POST /v1/projects': (r) => jsonResponse(project(r.body.slug), 201),
    });
    render(<ProjectList />);
    fireEvent.click(await screen.findByRole('button', { name: 'Nuovo progetto' }));
    expect(await form().findByText(/Il runner non risponde/)).toBeTruthy();
    type('Titolo', 'Casa');
    fireEvent.click(form().getByRole('button', { name: /Crea il progetto/ }));
    await waitFor(() => expect(here()).toBe('/progetti/casa'));
  });
});
