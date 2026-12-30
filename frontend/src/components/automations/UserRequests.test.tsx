// Le richieste degli utenti nella pagina delle approvazioni (docs/users/U4_ROLES_CONTRACT.md, 3, 4 e 5).
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { resetAccess, setLogin } from '../../api/access';
import type { AutomationApprovalItem } from '../../api/automationRuns';
import type { UserRequest } from '../../api/userRequests';
import { jsonResponse, mockBackend } from '../../test/backend';
import { AutomationsView } from './AutomationsView';

const AT = '2026-12-30T10:00:00Z';
const request = (over: Partial<UserRequest> = {}): UserRequest => ({
  id: 'q1', user_name: 'Bea', role_label: 'Famiglia', tool: 'video__scarica', question: 'Scaricare il film di prova?',
  detail: 'titolo: Prova', warning: null, status: 'pending', outcome: null, created_at: AT, expires_at: '2026-12-31T10:00:00Z', decided_at: null, ...over,
});
const approval: AutomationApprovalItem = {
  request_id: 'apr_1', run_id: 'thr-1', tool_name: 'strumento_di_prova', arguments: {}, status: 'pending', created_at: AT, risk_reason: 'prova',
} as AutomationApprovalItem;

beforeEach(() => setLogin(true));
afterEach(() => {
  cleanup();
  resetAccess();
  vi.useRealTimers();
});

interface Options {
  requests?: UserRequest[];
  approvals?: AutomationApprovalItem[];
  list?: () => Response;
  decide?: () => Response;
}

function setup({ requests = [request()], approvals = [], list, decide }: Options = {}) {
  const data = { requests };
  const backend = mockBackend({
    'GET /v1/automations': () => jsonResponse([]),
    'GET /v1/automations/runs': () => jsonResponse([]),
    'GET /v1/automations/approvals': () => jsonResponse(approvals),
    'GET /v1/automations/templates': () => jsonResponse([]),
    'GET /v1/automations/scheduler/jobs': () => jsonResponse({ running: true, jobs: [] }),
    'GET /v1/user-requests': (req) =>
      list
        ? list()
        : jsonResponse({ requests: req.search === '?all=true' ? data.requests : data.requests.filter((r) => r.status === 'pending') }),
    'POST /v1/user-requests/q1/approve': () => {
      if (decide) return decide();
      data.requests = data.requests.map((r) => (r.id === 'q1' ? { ...r, status: 'done', outcome: 'Eseguita.' } : r));
      return jsonResponse({ request: data.requests[0] });
    },
    'POST /v1/user-requests/q1/deny': () => {
      data.requests = data.requests.map((r) => (r.id === 'q1' ? { ...r, status: 'denied', outcome: 'Rifiutata.' } : r));
      return jsonResponse({ request: data.requests[0] });
    },
  });
  render(<AutomationsView />);
  const reads = () => backend.requests.filter((r) => r.path === '/v1/user-requests');
  return { ...backend, data, reads };
}

const tab = () => screen.getByRole('button', { name: /Approvazioni in attesa/ });
const openTab = () => fireEvent.click(tab());
const section = () => screen.findByRole('region', { name: 'Richieste degli utenti' });
const card = () => screen.findByTestId('user-request-q1');

describe('richieste degli utenti', () => {
  it('contano con le approvazioni, nella scheda e nell\'intestazione', async () => {
    setup({ requests: [request(), request({ id: 'q2' })], approvals: [approval] });
    await waitFor(() => expect(tab().textContent!.trim()).toBe('Approvazioni in attesa3'));
    expect(screen.getByText('Approvazioni:').parentElement!.textContent).toBe('Approvazioni:3');
  });

  it('dice chi chiede, con che ruolo, cosa e il dettaglio', async () => {
    setup();
    openTab();
    const entry = await card();
    expect(entry.textContent).toContain('Chiede Bea · ruolo «Famiglia»');
    expect(within(entry).getByText('Scaricare il film di prova?')).toBeTruthy();
    expect(within(entry).getByText('Testo che viene da Bea:')).toBeTruthy();
    expect(within(entry).getByText('titolo: Prova')).toBeTruthy();
    expect(within(entry).getByText('video__scarica')).toBeTruthy();
    // Con una richiesta in attesa non si dice che non c'è niente da approvare
    expect(screen.queryByText('Nessuna approvazione pendente')).toBeNull();
    expect(screen.getByText("Nessun'altra approvazione in attesa.")).toBeTruthy();
  });

  it('il dettaglio si mostra com\'è scritto: niente Markdown, niente HTML', async () => {
    const detail = '# Titolo\n**grassetto** [apri](https://esempio.org) <img src="https://esempio.org/x.png" onerror="alert(1)">';
    setup({ requests: [request({ detail, question: '**Posso?** <a href="#">qui</a>' })] });
    openTab();
    const entry = await card();
    const shown = within(entry).getByText('Testo che viene da Bea:').nextElementSibling!;
    expect(shown.textContent).toBe(detail);
    expect(shown.children).toHaveLength(0);
    expect(entry.querySelector('a, img, h1')).toBeNull();
    expect(entry.textContent).toContain('**Posso?** <a href="#">qui</a>');
  });

  it('l\'avviso sta sopra «Approva», come testo', async () => {
    const warning = 'Attenti: **questa** cancella <b>tutto</b>.';
    setup({ requests: [request({ warning })] });
    openTab();
    const entry = await card();
    const shown = within(entry).getByText(warning, { exact: false });
    expect(shown.textContent).toBe(`Attenzione: ${warning}`);
    expect(shown.querySelector('b, strong')).toBeNull();
    const approve = within(entry).getByRole('button', { name: 'Approva' });
    expect(shown.compareDocumentPosition(approve) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it('senza avviso non c\'è niente in più', async () => {
    setup();
    openTab();
    expect((await card()).textContent).not.toContain('Attenzione');
  });

  it('un dettaglio lungo c\'è tutto, in un riquadro che scorre e si raggiunge con la tastiera', async () => {
    const detail = `${'riga di prova\n'.repeat(285)}fine`;
    expect(detail.length).toBeGreaterThan(3900);
    setup({ requests: [request({ detail })] });
    openTab();
    const box = within(await card()).getByRole('group', { name: 'Testo che viene da Bea' });
    expect(box.textContent).toBe(detail);
    expect(box.className).toContain('overflow-y-auto');
    expect(box.className).not.toMatch(/line-clamp|truncate|text-ellipsis/);
    expect(box.tabIndex).toBe(0);
  });

  it.each([
    ['Approva', 'approve', 'Fatta: Eseguita.'],
    ['Rifiuta', 'deny', 'Rifiutata: Rifiutata.'],
  ])('«%s» la decide, la toglie dall\'attesa e dice l\'esito', async (name, path, message) => {
    const { requests } = setup();
    openTab();
    fireEvent.click(within(await card()).getByRole('button', { name }));
    await screen.findByText(message);
    await screen.findByText('Nessuna richiesta in attesa.');
    expect(requests.filter((r) => r.method === 'POST').map((r) => r.path)).toEqual([`/v1/user-requests/q1/${path}`]);
    expect(tab().textContent!.trim()).toBe('Approvazioni in attesa');
    expect(screen.getByText('Nessuna approvazione pendente')).toBeTruthy();
  });

  it('già chiusa: lo dice e rilegge l\'elenco', async () => {
    const { data, reads } = setup({ decide: () => jsonResponse({ detail: { code: 'closed' } }, 409) });
    openTab();
    const entry = await card();
    data.requests = [request({ status: 'expired' })];
    const before = reads().length;
    fireEvent.click(within(entry).getByRole('button', { name: 'Approva' }));
    await screen.findByText('Questa richiesta non è più in attesa: è scaduta o è già stata decisa.');
    await screen.findByText('Nessuna richiesta in attesa.');
    expect(reads().length).toBeGreaterThan(before);
  });

  it('una che non c\'è più si dice in parole', async () => {
    setup({ decide: () => jsonResponse({ detail: { code: 'not_found' } }, 404) });
    openTab();
    fireEvent.click(within(await card()).getByRole('button', { name: 'Approva' }));
    await screen.findByText("Questa richiesta non c'è più.");
  });

  it('le chiuse si leggono solo quando si chiedono', async () => {
    const { reads } = setup({ requests: [request({ status: 'denied', outcome: 'Rifiutata.' })] });
    openTab();
    await screen.findByText('Nessuna richiesta in attesa.');
    expect(reads().every((r) => r.search === '?all=false')).toBe(true);
    fireEvent.click(screen.getByRole('button', { name: 'Mostra anche le chiuse' }));
    const entry = await card();
    expect(entry.textContent).toContain('Rifiutata — Rifiutata.');
    expect(within(entry).queryByRole('button')).toBeNull();
    expect(reads().at(-1)!.search).toBe('?all=true');
    expect(tab().textContent!.trim()).toBe('Approvazioni in attesa');
  });

  it('si rileggono ogni 10 secondi, come le approvazioni', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const { reads } = setup();
    await waitFor(() => expect(reads()).toHaveLength(1));
    await act(() => vi.advanceTimersByTimeAsync(10_000));
    expect(reads()).toHaveLength(2);
  });

  it('senza login non si chiede niente', async () => {
    resetAccess();
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const { reads } = setup({ approvals: [approval] });
    openTab();
    await screen.findByText('Elimina richiesta', { exact: false }).catch(() => {});
    await act(() => vi.advanceTimersByTimeAsync(30_000));
    expect(reads()).toEqual([]);
    expect(screen.queryByRole('region', { name: 'Richieste degli utenti' })).toBeNull();
  });

  it.each([403, 404])('dopo un %s non si chiede più', async (status) => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const { reads } = setup({ list: () => jsonResponse({ detail: 'no' }, status) });
    openTab();
    await waitFor(() => expect(reads()).toHaveLength(1));
    await act(() => vi.advanceTimersByTimeAsync(60_000));
    expect(reads()).toHaveLength(1);
    expect(screen.queryByRole('region', { name: 'Richieste degli utenti' })).toBeNull();
  });

  it('un errore passeggero lascia l\'elenco e si riprova', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let down = false;
    const { reads } = setup({ list: () => (down ? jsonResponse({ detail: 'giù' }, 502) : jsonResponse({ requests: [request()] })) });
    openTab();
    await section();
    await card();
    down = true;
    await act(() => vi.advanceTimersByTimeAsync(20_000));
    expect(reads().length).toBeGreaterThanOrEqual(3);
    expect(screen.getByTestId('user-request-q1')).toBeTruthy();
  });
});
