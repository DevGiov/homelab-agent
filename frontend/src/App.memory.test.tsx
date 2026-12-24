// Incognito, isolata e pulita attraverso l'app intera: cosa resta passando da una conversazione all'altra
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { App } from './App';
import { jsonResponse, mockBackend, sseResponse, type RecordedRequest } from './test/backend';

const THREADS = [
  { thread_id: 'thr-1', title: 'Volo di prova', last_message: 'Fatto', checkpoint_count: 2, isolated: true, clean: false },
  { thread_id: 'thr-2', title: 'Backup di prova', last_message: 'Fatto', checkpoint_count: 1, isolated: false, clean: true },
  { thread_id: 'thr-3', title: 'Normale', last_message: 'Fatto', checkpoint_count: 1, isolated: false, clean: false },
];

function setupBackend() {
  return mockBackend(
    {
      'GET /v1/threads': () => jsonResponse(THREADS),
      'GET /v1/health': () => jsonResponse({ status: 'ok' }),
      'POST /v1/invoke_stream': () =>
        sseResponse([{ type: 'final', response: { mode: 'chat', response: 'Risposta' } }, '[DONE]']),
    },
    [
      [/^\/v1\/incognito\/[^/]+$/, () => new Response(null, { status: 204 })],
      [/^\/v1\/threads\/[^/]+\/modes$/, () => jsonResponse({ isolated: false, clean: false, remembered: 0 })],
      [/^\/v1\/threads\/[^/]+$/, () => jsonResponse({ messages: [] })],
    ],
  );
}

const threadList = () => within(screen.getByRole('list', { name: 'Conversazioni' }));
const openThread = (name: RegExp) => fireEvent.click(threadList().getByRole('link', { name }));
const newThread = () => fireEvent.click(screen.getByRole('button', { name: 'Nuova conversazione' }));
const toggle = (name: string) => {
  if (!screen.queryByRole('dialog', { name: "Opzioni dell'invio" })) fireEvent.click(screen.getByRole('button', { name: 'Opzioni' }));
  return screen.getByRole('checkbox', { name: new RegExp(`^${name}`) }) as HTMLInputElement;
};
const send = (text: string) => {
  const box = screen.getByRole('textbox', { name: 'Messaggio' });
  fireEvent.change(box, { target: { value: text } });
  fireEvent.keyDown(box, { key: 'Enter' });
};
const deletes = (requests: RecordedRequest[]) => requests.filter((r) => r.path.startsWith('/v1/incognito/')).map((r) => [r.method, r.path]);
const sent = (requests: RecordedRequest[]) => requests.filter((r) => r.path === '/v1/invoke_stream').map((r) => r.body);

beforeEach(() => {
  Element.prototype.scrollIntoView = vi.fn();
  vi.spyOn(console, 'warn').mockImplementation(() => {});
  window.history.replaceState(null, '', '/');
});
afterEach(cleanup);

async function renderApp() {
  render(<App />);
  await screen.findByRole('link', { name: /^Volo di prova/ });
}

/** Il primo messaggio di una conversazione in incognito, a turno finito. */
async function incognitoTurn() {
  fireEvent.click(toggle('Incognito'));
  send('domanda riservata');
  await screen.findByText('Risposta');
  return window.location.pathname.slice('/c/'.length);
}

describe('App: incognito', () => {
  it('non compare nell\'elenco né nel titolo, resta in incognito e si cancella quando se ne apre un\'altra', async () => {
    const { requests } = setupBackend();
    await renderApp();
    const id = await incognitoTurn();
    expect(sent(requests)[0]).toMatchObject({ incognito: true });
    expect(threadList().getAllByRole('link')).toHaveLength(3);
    expect(document.title).not.toContain('domanda riservata');

    // Un'altra vista non è un'altra conversazione: tornando si ritrova, ancora in incognito
    fireEvent.click(within(screen.getByRole('navigation', { name: 'Viste' })).getByRole('link', { name: 'Metriche' }));
    fireEvent.click(within(screen.getByRole('navigation', { name: 'Viste' })).getByRole('link', { name: 'Chat' }));
    await screen.findByText('domanda riservata');
    expect(screen.getByTestId('memory-banner').textContent).toContain('Incognito');
    send('seconda');
    await waitFor(() => expect(sent(requests)).toHaveLength(2));
    expect(sent(requests)[1]).toMatchObject({ incognito: true, thread_id: id });
    await waitFor(() => expect(screen.getAllByText('Risposta')).toHaveLength(2));
    expect(deletes(requests)).toEqual([]);
    expect(requests.some((r) => r.method === 'GET' && r.path === `/v1/threads/${id}`)).toBe(false);

    openThread(/^Normale/);
    await waitFor(() => expect(deletes(requests)).toEqual([['DELETE', `/v1/incognito/${id}`]]));
    expect(screen.queryByText('domanda riservata')).toBeNull();
    expect(screen.queryByTestId('memory-banner')).toBeNull();
  });

  it('dopo l\'incognito una nuova conversazione è normale', async () => {
    const { requests } = setupBackend();
    await renderApp();
    await incognitoTurn();
    newThread();
    await waitFor(() => expect(deletes(requests)).toHaveLength(1));
    expect(toggle('Incognito').checked).toBe(false);
    expect(toggle('Isolata').checked).toBe(false);
    send('normale');
    await waitFor(() => expect(sent(requests)).toHaveLength(2));
    expect(sent(requests)[1].incognito).toBe(false);
  });

  it('una conversazione salvata non chiama la cancellazione quando la si lascia', async () => {
    const { requests } = setupBackend();
    await renderApp();
    openThread(/^Normale/);
    openThread(/^Volo di prova/);
    newThread();
    expect(deletes(requests)).toEqual([]);
  });
});

describe('App: elenco delle conversazioni', () => {
  it('segna le isolate e le pulite con un\'icona dal nome leggibile', async () => {
    setupBackend();
    await renderApp();
    const marks = (name: RegExp) =>
      within(threadList().getByRole('link', { name })).queryAllByRole('img').map((i) => i.getAttribute('aria-label'));
    expect(marks(/^Volo di prova/)).toEqual(['Conversazione isolata']);
    expect(marks(/^Backup di prova/)).toEqual(['Conversazione pulita']);
    expect(marks(/^Normale/)).toEqual([]);
  });

  it('dopo un cambio di modalità l\'elenco si rilegge', async () => {
    const { requests } = setupBackend();
    await renderApp();
    openThread(/^Normale/);
    await waitFor(() => expect(toggle('Pulita').disabled).toBe(false));
    const lists = () => requests.filter((r) => r.method === 'GET' && r.path === '/v1/threads').length;
    const before = lists();
    fireEvent.click(toggle('Pulita'));
    await waitFor(() => expect(lists()).toBeGreaterThan(before));
  });
});
