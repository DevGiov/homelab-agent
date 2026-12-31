// Il riquadro «Revisione»: dice com'è andata, la fa partire, la segue finché gira e accende quella settimanale.
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Proposal } from '../../api/perception';
import type { ReviewStatus } from '../../api/review';
import { subscribeProposalsChanged } from '../../hooks/proposalEvents';
import { jsonResponse, mockBackend } from '../../test/backend';
import { proposal } from '../../test/perception';
import { ProposalsView } from './ProposalsView';
import { whenText } from './proposalText';
import { REVIEW_POLL_MS } from './useReview';

const FINISHED = '2026-12-20T01:30:00+00:00';
const LATER = '2026-12-27T02:10:00+00:00';
const NEVER = "Non ho ancora fatto nessuna revisione.";
const RUNNING = "Sto rileggendo le conversazioni. L'elenco si aggiorna quando ho finito.";

const review = (over: Partial<ReviewStatus> = {}): ReviewStatus => ({
  enabled: false,
  running: false,
  last_run: null,
  conversations: 0,
  problems: 0,
  failed: false,
  ...over,
});

interface Options {
  status?: ReviewStatus;
  get?: () => Response | Promise<Response>;
  post?: () => Response | Promise<Response>;
  put?: (body: { enabled: boolean }) => Response | Promise<Response>;
}

/** Il server finto: `server.status` è ciò che GET /v1/review risponde, `server.proposals` l'elenco. */
function setup({ status = review(), get, post, put }: Options = {}) {
  const server = { status, proposals: [] as Proposal[] };
  const backend = mockBackend({
    'GET /v1/review': get ?? (() => jsonResponse(server.status)),
    'POST /v1/review':
      post ??
      (() => {
        server.status = { ...server.status, running: true };
        return jsonResponse({ started: true }, 202);
      }),
    'PUT /v1/review': (req) => {
      if (put) return put(req.body);
      server.status = { ...server.status, enabled: req.body.enabled };
      return jsonResponse(server.status);
    },
    'GET /v1/proposals': () => jsonResponse({ proposals: server.proposals, total: server.proposals.length }),
    'GET /v1/devices': () => jsonResponse([]),
    'GET /v1/perception/status': () => jsonResponse({ enabled: true, counts: {}, today: {}, waiting: {}, last_error: null }),
    'GET /v1/perception/sources': () => jsonResponse({ sources: [{ source_id: 'x' }] }),
  });
  const view = render(<ProposalsView onOpenConversation={() => {}} />);
  const calls = (method: string, path = '/v1/review') => backend.requests.filter((r) => r.method === method && r.path === path);
  const reads = () => calls('GET', '/v1/proposals');
  return { ...backend, ...view, server, calls, reads };
}

const wait = (ms = 0) => act(() => vi.advanceTimersByTimeAsync(ms));
/** Con i timer finti fin dall'inizio, e le prime risposte già arrivate. */
async function started(options: Options = {}) {
  vi.useFakeTimers();
  const rest = setup(options);
  await wait();
  await wait();
  return rest;
}

const box = () => within(screen.getByRole('region', { name: 'Revisione' }));
const hasBox = () => screen.queryByRole('region', { name: 'Revisione' }) !== null;
const button = () => box().getByRole('button', { name: 'Rivedi adesso' });
const weekly = () => box().getByRole('checkbox', { name: 'Ogni settimana' }) as HTMLInputElement;
const busy = () => button().getAttribute('aria-disabled') === 'true';
const click = async (element: HTMLElement) => {
  fireEvent.click(element);
  await wait();
};

function visibility(state: DocumentVisibilityState) {
  Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => state });
  document.dispatchEvent(new Event('visibilitychange'));
}

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  Reflect.deleteProperty(document, 'visibilityState');
});

describe('lo stato', () => {
  it('mai fatta: che cosa fa, il pulsante, l\'interruttore spento', async () => {
    await started();
    expect(box().getByText(/Le legge solo il modello locale, a casa\./)).toBeTruthy();
    expect(box().getByRole('status').textContent).toBe(NEVER);
    expect(busy()).toBe(false);
    expect(weekly().checked).toBe(false);
  });

  it('finita: quando e quante conversazioni ha letto', async () => {
    await started({ status: review({ enabled: true, last_run: FINISHED, conversations: 12 }) });
    expect(box().getByRole('status').textContent).toBe(`Ultima revisione finita ${whenText(FINISHED)}. Conversazioni lette: 12.`);
    expect(weekly().checked).toBe(true);
  });

  it.each([
    [true, "Ci riproverò un'altra notte."],
    [false, 'Puoi riprovare adesso.'],
  ])('non finita, con quella settimanale %s: lo dice, e dice che cosa succede dopo', async (enabled, next) => {
    await started({ status: review({ enabled, failed: true, last_run: FINISHED, conversations: 2 }) });
    expect(box().getByRole('status').textContent).toBe(`L'ultima revisione non è finita: il modello non rispondeva. ${next}`);
    expect(busy()).toBe(false);
  });

  it('un server che non ce l\'ha (404): il riquadro non compare, il resto sì', async () => {
    const { calls } = await started({ get: () => jsonResponse({ detail: 'Not Found' }, 404) });
    expect(calls('GET')).toHaveLength(1);
    expect(hasBox()).toBe(false);
    expect(screen.queryByRole('alert')).toBeNull();
    expect(screen.getByText("Non c'è niente da decidere.")).toBeTruthy();
  });

  it('sta solo tra le cose da decidere', async () => {
    await started();
    await click(screen.getByRole('tab', { name: 'Decise' }));
    expect(hasBox()).toBe(false);
    await click(screen.getByRole('tab', { name: 'Da decidere' }));
    expect(hasBox()).toBe(true);
  });
});

describe('mentre gira', () => {
  it('passati a «Decise», una risposta arrivata tardi non rilegge l\'elenco di prima', async () => {
    let late: ((response: Response) => void) | undefined;
    let hold = false;
    const { reads } = await started({
      get: () => (hold ? new Promise<Response>((resolve) => (late = resolve)) : jsonResponse(review({ last_run: FINISHED }))),
    });
    hold = true;
    act(() => visibility('visible'));
    await wait();
    await click(screen.getByRole('tab', { name: 'Decise' }));
    const before = reads().length;
    late!(jsonResponse(review({ last_run: LATER })));
    await wait();
    await wait();
    expect(reads()).toHaveLength(before);
  });

  it('si aggiorna da sola, e quando finisce rilegge l\'elenco e il numero', async () => {
    const changed = vi.fn();
    const unsubscribe = subscribeProposalsChanged(changed);
    const { server, calls, reads } = await started({ status: review({ running: true }) });
    expect(box().getByRole('status').textContent).toBe(RUNNING);
    expect(busy()).toBe(true);
    await click(button());
    expect(calls('POST')).toHaveLength(0);

    await wait(REVIEW_POLL_MS - 100);
    expect(calls('GET')).toHaveLength(1);
    await wait(100);
    expect(calls('GET')).toHaveLength(2);
    expect(reads()).toHaveLength(1);

    server.status = review({ last_run: LATER, conversations: 3 });
    server.proposals = [proposal({ type: 'fix', title: 'Una correzione finta', source_id: 'review' })];
    await wait(REVIEW_POLL_MS);
    await wait();
    expect(busy()).toBe(false);
    expect(box().getByRole('status').textContent).toContain('Conversazioni lette: 3.');
    expect(reads()).toHaveLength(2);
    expect(screen.getByRole('heading', { name: 'Una correzione finta' })).toBeTruthy();
    expect(changed).toHaveBeenCalledTimes(1);

    // Finita, non chiede più niente
    await wait(REVIEW_POLL_MS * 3);
    expect(calls('GET')).toHaveLength(3);
    unsubscribe();
  });

  it('una lettura non riuscita non toglie il riquadro, e si riprova', async () => {
    let broken = false;
    const { calls } = await started({
      get: () => (broken ? jsonResponse({ detail: 'Guasto finto' }, 500) : jsonResponse(review({ running: true }))),
    });
    broken = true;
    await wait(REVIEW_POLL_MS);
    expect(box().getByRole('status').textContent).toBe(RUNNING);
    broken = false;
    await wait(REVIEW_POLL_MS);
    expect(calls('GET')).toHaveLength(3);
  });

  it('con la pagina nascosta si ferma, e tornando rilegge subito', async () => {
    const { calls } = await started({ status: review({ running: true }) });
    act(() => visibility('hidden'));
    await wait(REVIEW_POLL_MS * 3);
    expect(calls('GET')).toHaveLength(1);
    act(() => visibility('visible'));
    await wait();
    expect(calls('GET')).toHaveLength(2);
    await wait(REVIEW_POLL_MS);
    expect(calls('GET')).toHaveLength(3);
  });

  it('lasciando la pagina non chiede più niente', async () => {
    const { calls, unmount } = await started({ status: review({ running: true }) });
    unmount();
    await wait(REVIEW_POLL_MS * 3);
    act(() => visibility('visible'));
    await wait();
    expect(calls('GET')).toHaveLength(1);
  });

  it('un giro finito mentre la pagina era nascosta fa rileggere l\'elenco', async () => {
    const { server, reads } = await started({ status: review({ last_run: FINISHED }) });
    act(() => visibility('hidden'));
    server.status = review({ last_run: LATER, conversations: 1 });
    act(() => visibility('visible'));
    await wait();
    expect(reads()).toHaveLength(2);
    // Lo stesso giro riletto non rilegge di nuovo
    act(() => visibility('visible'));
    await wait();
    expect(reads()).toHaveLength(2);
  });
});

describe('«Rivedi adesso»', () => {
  it('parte, tiene il focus, e alla fine rilegge l\'elenco', async () => {
    const { server, calls, reads } = await started();
    button().focus();
    await click(button());
    expect(calls('POST')).toHaveLength(1);
    expect(box().getByRole('status').textContent).toBe(RUNNING);
    expect(busy()).toBe(true);
    expect(document.activeElement).toBe(button());

    server.status = review({ last_run: LATER, conversations: 4 });
    await wait(REVIEW_POLL_MS);
    await wait();
    expect(busy()).toBe(false);
    expect(reads()).toHaveLength(2);
    // Non ha acceso quella settimanale
    expect(weekly().checked).toBe(false);
    expect(calls('PUT')).toHaveLength(0);
  });

  it('due clic di seguito mandano una richiesta sola', async () => {
    const { calls } = await started({ post: () => new Promise<Response>(() => {}) });
    await click(button());
    expect(busy()).toBe(true);
    await click(button());
    expect(calls('POST')).toHaveLength(1);
  });

  it('ce n\'è già una: la segue', async () => {
    const { server, calls, reads } = await started({ post: () => jsonResponse({ started: false, reason: 'running' }) });
    server.status = review({ running: true });
    await click(button());
    expect(box().getByRole('status').textContent).toBe(RUNNING);
    expect(box().queryByRole('alert')).toBeNull();
    server.status = review({ last_run: LATER });
    await wait(REVIEW_POLL_MS);
    await wait();
    expect(calls('GET')).toHaveLength(2);
    expect(reads()).toHaveLength(2);
  });

  it('l\'errore del server si vede nel riquadro, e si può riprovare', async () => {
    const { calls } = await started({ post: () => jsonResponse({ detail: 'Guasto finto' }, 500) });
    await click(button());
    expect(box().getByRole('alert').textContent).toBe('La revisione non è partita: Guasto finto');
    expect(busy()).toBe(false);
    await wait(REVIEW_POLL_MS * 2);
    expect(calls('GET')).toHaveLength(1);
    await click(button());
    expect(calls('POST')).toHaveLength(2);
  });
});

describe('«Ogni settimana»', () => {
  it('si accende e si spegne', async () => {
    const { calls } = await started();
    await click(weekly());
    expect(weekly().checked).toBe(true);
    await click(weekly());
    expect(weekly().checked).toBe(false);
    expect(calls('PUT').map((r) => r.body)).toEqual([{ enabled: true }, { enabled: false }]);
    expect(calls('POST')).toHaveLength(0);
  });

  it('se non riesce lo dice, e l\'interruttore torna com\'è davvero', async () => {
    let answer!: (response: Response) => void;
    const { calls } = await started({ put: () => new Promise<Response>((resolve) => (answer = resolve)) });
    await click(weekly());
    expect(weekly().checked).toBe(true);
    await click(weekly());
    expect(calls('PUT')).toHaveLength(1);
    answer(jsonResponse({ detail: 'Guasto finto' }, 500));
    await wait();
    await wait();
    expect(box().getByRole('alert').textContent).toBe('La modifica non è riuscita: Guasto finto');
    expect(weekly().checked).toBe(false);
    // Il valore vero si richiede al server
    expect(calls('GET')).toHaveLength(2);
  });

  it('una lettura chiesta prima della modifica non la rimette com\'era', async () => {
    let late: ((response: Response) => void) | undefined;
    let hold = false;
    await started({
      get: () => (hold ? new Promise<Response>((resolve) => (late = resolve)) : jsonResponse(review())),
    });
    hold = true;
    act(() => visibility('visible'));
    await wait();
    await click(weekly());
    late!(jsonResponse(review({ enabled: false })));
    await wait();
    expect(weekly().checked).toBe(true);
  });
});
