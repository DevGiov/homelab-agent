// La voce «Proposte» nella navigazione, con il numero, e la conversazione nata accettandone una.
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { App } from './App';
import { jsonResponse, mockBackend } from './test/backend';
import { proposal } from './test/perception';
import './components/proposals/ProposalsView';

beforeEach(() => {
  localStorage.clear();
  window.history.replaceState(null, '', '/proposte');
});

afterEach(() => {
  cleanup();
  window.history.replaceState(null, '', '/');
});

function setup(total: number) {
  let accepted = false;
  return mockBackend(
    {
      // La conversazione compare nell'elenco solo dopo che la proposta è stata accettata
      'GET /v1/threads': () =>
        jsonResponse(accepted ? [{ thread_id: 'thread_perception_prp_1', title: 'Pane', last_message: null, checkpoint_count: 0 }] : []),
      'GET /v1/health': () => jsonResponse({ status: 'ok' }),
      'GET /v1/proposals': () => jsonResponse({ proposals: total ? [proposal()] : [], total }),
      'POST /v1/proposals/prp_1/accept': () => {
        accepted = true;
        return jsonResponse({
          proposal: proposal({ status: 'accepted', result: { kind: 'conversation', thread_id: 'thread_perception_prp_1' } }),
          already: false,
        });
      },
    },
    [[/^\/v1\/threads\/[^/]+$/, () => jsonResponse({ messages: [{ id: 'u', sender: 'user', content: 'Cosa: il pane', timestamp: '10:00' }] })]],
  );
}

const nav = () => within(screen.getByRole('navigation', { name: 'Viste', hidden: true }));

describe('navigazione', () => {
  it('la voce sta accanto al calendario e porta il numero di quelle in attesa', async () => {
    setup(4);
    render(<App />);
    const link = nav().getByRole('link', { name: /^Proposte/, hidden: true });
    expect(link.getAttribute('href')).toBe('/proposte');
    expect(link.getAttribute('aria-current')).toBe('page');
    await waitFor(() => expect(link.textContent).toBe('Proposte4 in attesa'));
    const names = nav().getAllByRole('link', { hidden: true }).map((a) => a.getAttribute('href'));
    expect(names.indexOf('/proposte')).toBe(names.indexOf('/calendario') + 1);
  });

  it('senza niente in attesa non c\'è nessun numero', async () => {
    const { requests } = setup(0);
    render(<App />);
    await waitFor(() => expect(requests.some((r) => r.path === '/v1/proposals')).toBe(true));
    expect(nav().getByRole('link', { name: /^Proposte/, hidden: true }).textContent).toBe('Proposte');
  });

  it('«Apri la conversazione» ci arriva, anche se l\'elenco non l\'aveva ancora', async () => {
    setup(1);
    render(<App />);
    fireEvent.click(await screen.findByRole('button', { name: "Parlane con l'assistente" }));
    fireEvent.click(await screen.findByRole('link', { name: 'Apri la conversazione' }));
    await waitFor(() => expect(window.location.pathname).toBe('/c/thread_perception_prp_1'));
    expect(await screen.findByText('Cosa: il pane')).toBeTruthy();
    expect(window.location.pathname).toBe('/c/thread_perception_prp_1');
  });
});
