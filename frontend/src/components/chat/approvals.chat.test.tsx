// Le richieste di approvazione nella chat, con lo stato e la conversazione veri (docs/security/APPROVALS_UX_CONTRACT.md):
// decise qui o altrove, a metà della cronologia, riprese dopo un ricaricamento, seguite da una seconda richiesta.
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import { useChat } from '../../hooks/useChat';
import { jsonResponse, mockBackend, openSseResponse, sseResponse } from '../../test/backend';
import { MessageList } from './MessageList';

const THREAD = 't1';
const TECHNICAL = "Il tool 'media__download_film' richiede conferma esplicita. ID richiesta: 'apr_1'.";

beforeAll(() => {
  Element.prototype.scrollIntoView = vi.fn();
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const models = { defaultModel: null, providers: [] } as never;

function Page() {
  const chat = useChat(THREAD);
  return (
    <MessageList
      messages={chat.currentMessages}
      threadId={THREAD}
      isLoading={chat.isLoadingChat}
      isPaused={false}
      actions={{
        onExecutePlan: () => {},
        onOpenImage: () => {},
        onRegenerate: () => {},
        onApprovalResolved: chat.handleApprovalResolved,
        onTaskFinished: () => void chat.loadThreadHistory(THREAD),
      }}
      models={models}
      editDefaults={{ mode: 'auto', model: null }}
    />
  );
}

const user = (id: string, content: string) => ({ id, sender: 'user', content, timestamp: '10:00' });
const answer = (id: string, content: string) => ({ id, sender: 'assistant', content, timestamp: '10:01' });

/** Il messaggio con la richiesta come lo dà la cronologia: testo tecnico, passo della traccia, stato del server. */
const request = (id: string, requestId: string, question: string, status = 'pending', action: string | null = null) => ({
  ...answer(id, TECHNICAL),
  approval_required: true,
  request_id: requestId,
  tool_used: 'media__download_film',
  execution_trace: [{ step_id: 1, tool_name: 'media__download_film', approval_required: true, request_id: requestId, args: { title: 'Uno' } }],
  approval_state: { request_id: requestId, status, action, question },
});

const final = (response: Record<string, unknown>, extra: Record<string, unknown> = {}) => ({
  type: 'final',
  response: { mode: 'act', response: 'Fatto.', ...response },
  ...extra,
});

const listed = (...ids: string[]) => () =>
  jsonResponse({ pending: ids.map((request_id) => ({ request_id, tool_name: 'x', arguments: {}, thread_id: THREAD, mode: null, age_seconds: 1 })) });

const resumed = (requestId: string) => () => jsonResponse({ request_id: requestId, status: 'approved', resumed: true, thread_id: THREAD });

const history = (...reads: unknown[][]) => {
  let at = 0;
  return () => jsonResponse({ thread_id: THREAD, messages: reads[Math.min(at++, reads.length - 1)] });
};

const rows = () => screen.queryAllByTestId('approval-decided').map((r) => r.querySelector('button')!.textContent);
const yes = () => screen.queryByRole('button', { name: 'Sì' });
const questions = () => screen.queryAllByTestId('approval-question').map((q) => q.textContent);

describe('approvazioni nella chat', () => {
  it('la richiesta in attesa è una scheda al posto del testo, senza copia né rigenera', async () => {
    mockBackend({
      [`GET /v1/threads/${THREAD}`]: history([user('u1', 'Scarica Uno'), request('m1', 'apr_1', 'Scarico «Uno»?')]),
      'GET /v1/approvals': listed('apr_1'),
    });
    render(<Page />);
    await waitFor(() => expect(questions()).toEqual(['Scarico «Uno»?']));
    expect(document.body.textContent).not.toContain('richiede conferma esplicita');
    expect(screen.queryByTitle('Copia risposta')).toBeNull();
    expect(screen.queryByTitle('Rigenera risposta dal prompt precedente')).toBeNull();
  });

  it('nella cronologia: quella decisa è una riga senza bolla, quella in attesa più in alto resta decidibile e il pulsante ci porta', async () => {
    mockBackend({
      [`GET /v1/threads/${THREAD}`]: history([
        user('u1', 'Scarica Uno'),
        request('m1', 'apr_1', 'Scarico «Uno»?', 'denied', 'deny'),
        user('u2', 'Scarica Due'),
        request('m2', 'apr_2', 'Scarico «Due»?'),
        user('u3', 'Che ore sono?'),
        answer('m3', 'Le dieci.'),
      ]),
      'GET /v1/approvals': listed('apr_2'),
    });
    render(<Page />);
    await waitFor(() => expect(rows()).toEqual(['Rifiutato: Scarico «Uno»']));
    // Quella in attesa non è l'ultima: la posizione non la dà per decisa
    expect(questions()).toEqual(['Scarico «Due»?']);
    expect(yes()).toBeTruthy();
    expect(document.body.textContent).not.toContain('richiede conferma esplicita');

    fireEvent.click(screen.getByRole('button', { name: 'Serve una conferma' }));
    const card = screen.getByRole('group', { name: 'Richiesta di conferma' });
    expect(Element.prototype.scrollIntoView).toHaveBeenCalled();
    expect(document.activeElement).toBe(card);
  });

  it('decisa qui: la riga subito, poi la risposta prende il posto della richiesta', async () => {
    let stream!: ReturnType<typeof openSseResponse>;
    mockBackend({
      [`GET /v1/threads/${THREAD}`]: history([user('u1', 'Scarica Uno'), request('m1', 'apr_1', 'Scarico «Uno»?')]),
      'GET /v1/approvals': listed('apr_1'),
      'POST /v1/approvals/apr_1/resolve': resumed('apr_1'),
      [`GET /v1/threads/${THREAD}/stream`]: (_req, init) => (stream = openSseResponse([{ type: 'content', delta: 'Lo sto' }], init?.signal)),
    });
    render(<Page />);
    await waitFor(() => expect(yes()).toBeTruthy());
    fireEvent.click(yes()!);
    expect(rows()).toEqual(['Autorizzato: Scarico «Uno»']);
    await screen.findByText('Lo sto');
    expect(rows()).toEqual(['Autorizzato: Scarico «Uno»']);

    await act(async () => {
      stream.push([final({ response: 'Scaricato.' }, { replaces_message_id: 'm1' }), '[DONE]']);
      stream.end();
    });
    await screen.findByText('Scaricato.');
    expect(rows()).toEqual([]);
    expect(yes()).toBeNull();
  });

  it('se nel frattempo l\'utente ha scritto altro la riga resta e la risposta va in fondo', async () => {
    mockBackend({
      [`GET /v1/threads/${THREAD}`]: history([user('u1', 'Scarica Uno'), request('m1', 'apr_1', 'Scarico «Uno»?'), user('u2', 'Ciao'), answer('m2', 'Ciao.')]),
      'GET /v1/approvals': listed('apr_1'),
      'POST /v1/approvals/apr_1/resolve': resumed('apr_1'),
      [`GET /v1/threads/${THREAD}/stream`]: () => sseResponse([final({ response: 'Scaricato.' }), '[DONE]']),
    });
    render(<Page />);
    await waitFor(() => expect(yes()).toBeTruthy());
    fireEvent.click(yes()!);
    await screen.findByText('Scaricato.');
    expect(rows()).toEqual(['Autorizzato: Scarico «Uno»']);
    const text = screen.getByRole('region', { name: 'Messaggi' }).textContent!;
    expect(text.indexOf('Scaricato.')).toBeGreaterThan(text.indexOf('Ciao.'));
  });

  it('la ripresa finisce con una seconda richiesta, che prende il posto della prima e si decide allo stesso modo', async () => {
    let turns = 0;
    const { requests } = mockBackend({
      [`GET /v1/threads/${THREAD}`]: history([user('u1', 'Scarica Uno'), request('m1', 'apr_1', 'Scarico «Uno»?')]),
      'GET /v1/approvals': listed('apr_1', 'apr_2'),
      'POST /v1/approvals/apr_1/resolve': resumed('apr_1'),
      'POST /v1/approvals/apr_2/resolve': resumed('apr_2'),
      [`GET /v1/threads/${THREAD}/stream`]: () => {
        turns += 1;
        const second = {
          response: TECHNICAL,
          approval_required: true,
          request_id: 'apr_2',
          question: 'Seguo la serie?',
          execution_trace: [{ step_id: 2, tool_name: 'follow_series', approval_required: true, request_id: 'apr_2', question: 'Seguo la serie?' }],
        };
        return sseResponse([final(turns === 1 ? second : { response: 'Tutto fatto.' }, { replaces_message_id: 'm1' }), '[DONE]']);
      },
    });
    render(<Page />);
    await waitFor(() => expect(yes()).toBeTruthy());
    fireEvent.click(yes()!);
    await waitFor(() => expect(questions()).toEqual(['Seguo la serie?']));
    expect(rows()).toEqual([]);

    fireEvent.click(yes()!);
    await screen.findByText('Tutto fatto.');
    expect(questions()).toEqual([]);
    expect(rows()).toEqual([]);
    expect(requests.filter((r) => r.method === 'POST').map((r) => r.path)).toEqual(['/v1/approvals/apr_1/resolve', '/v1/approvals/apr_2/resolve']);
  });

  it('una richiesta arrivata in streaming a questa pagina ha un id suo: esce per il suo request_id', async () => {
    let turns = 0;
    mockBackend({
      [`GET /v1/threads/${THREAD}`]: () => jsonResponse({ thread_id: THREAD, messages: [user('u1', 'Scarica Uno')], is_active: turns === 0 }),
      'GET /v1/approvals': listed('apr_1'),
      'POST /v1/approvals/apr_1/resolve': resumed('apr_1'),
      [`GET /v1/threads/${THREAD}/stream`]: () => {
        turns += 1;
        const asked = {
          response: TECHNICAL,
          approval_required: true,
          request_id: 'apr_1',
          execution_trace: [{ step_id: 1, tool_name: 'x', approval_required: true, request_id: 'apr_1', question: 'Scarico «Uno»?' }],
        };
        return sseResponse([turns === 1 ? final(asked) : final({ response: 'Scaricato.' }, { replaces_message_id: 'srv1' }), '[DONE]']);
      },
    });
    render(<Page />);
    await waitFor(() => expect(yes()).toBeTruthy());
    fireEvent.click(yes()!);
    await screen.findByText('Scaricato.');
    expect(rows()).toEqual([]);
    expect(questions()).toEqual([]);
  });

  it('ricaricata a metà della ripresa: la riga, la risposta che arriva, poi solo la risposta', async () => {
    let stream!: ReturnType<typeof openSseResponse>;
    mockBackend({
      [`GET /v1/threads/${THREAD}`]: () =>
        jsonResponse({ thread_id: THREAD, is_active: true, messages: [user('u1', 'Scarica Uno'), request('m1', 'apr_1', 'Scarico «Uno»?', 'approved', 'approve')] }),
      [`GET /v1/threads/${THREAD}/stream`]: (_req, init) => (stream = openSseResponse([{ type: 'content', delta: 'Lo sto' }], init?.signal)),
    });
    render(<Page />);
    await screen.findByText('Lo sto');
    expect(rows()).toEqual(['Autorizzato: Scarico «Uno»']);
    expect(yes()).toBeNull();

    await act(async () => {
      stream.push([final({ response: 'Scaricato.' }, { replaces_message_id: 'm1' }), '[DONE]']);
      stream.end();
    });
    await screen.findByText('Scaricato.');
    expect(rows()).toEqual([]);
  });

  it('decisa altrove mentre la chat è aperta: la conversazione si rilegge', async () => {
    const before = [user('u1', 'Scarica Uno'), request('m1', 'apr_1', 'Scarico «Uno»?')];
    mockBackend({
      [`GET /v1/threads/${THREAD}`]: history(before, [user('u1', 'Scarica Uno'), answer('m1', 'Scaricato da Automazioni.')]),
      'GET /v1/approvals': listed(),
    });
    render(<Page />);
    await screen.findByText('Scaricato da Automazioni.');
    expect(yes()).toBeNull();
    expect(questions()).toEqual([]);
  });

  it('tre pressioni su una richiesta già chiusa (409): una chiamata, lo stato vero e la conversazione riletta', async () => {
    const { requests } = mockBackend({
      [`GET /v1/threads/${THREAD}`]: history(
        [user('u1', 'Scarica Uno'), request('m1', 'apr_1', 'Scarico «Uno»?')],
        [user('u1', 'Scarica Uno'), request('m1', 'apr_1', 'Scarico «Uno»?', 'denied', 'deny')]
      ),
      'GET /v1/approvals': listed('apr_1'),
      'POST /v1/approvals/apr_1/resolve': () => jsonResponse({ detail: { code: 'already_resolved', action: 'denied' } }, 409),
    });
    render(<Page />);
    await waitFor(() => expect(yes()).toBeTruthy());
    const button = yes()!;
    fireEvent.click(button);
    fireEvent.click(button);
    fireEvent.click(button);
    await waitFor(() => expect(rows()).toEqual(['Rifiutato: Scarico «Uno»']));
    await waitFor(() => expect(requests.filter((r) => r.path === `/v1/threads/${THREAD}`)).toHaveLength(2));
    expect(requests.filter((r) => r.method === 'POST')).toHaveLength(1);
    expect(within(screen.getByRole('region', { name: 'Messaggi' })).getByRole('status').textContent).toContain('già risolta (rifiutata)');
  });
});
