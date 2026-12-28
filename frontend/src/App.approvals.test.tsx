// Una richiesta di una chat decisa dalla pagina Automazioni: tornando alla conversazione il turno è ripartito.
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { App } from './App';
import { jsonResponse, mockBackend, sseResponse } from './test/backend';

import './components/automations/AutomationsView';

const TECHNICAL = "Il tool 'media__download_film' richiede conferma esplicita.";

beforeEach(() => {
  Element.prototype.scrollIntoView = vi.fn();
  vi.spyOn(console, 'warn').mockImplementation(() => {});
});

afterEach(() => {
  cleanup();
  window.history.replaceState(null, '', '/');
  vi.unstubAllGlobals();
});

describe('App: approvazione decisa da Automazioni', () => {
  it('«Apri la chat» porta alla conversazione, dove resta solo la risposta', async () => {
    let decided = false;
    const pending = {
      request_id: 'apr_1',
      run_id: 'thr-1',
      tool_name: 'media__download_film',
      arguments: {},
      question: 'Scarico «Uno»?',
    };
    const { requests } = mockBackend(
      {
        'GET /v1/threads': () => jsonResponse([{ thread_id: 'thr-1', title: 'Film', last_message: '', checkpoint_count: 1 }]),
        'GET /v1/projects': () => jsonResponse({ available: true, reason: null, repo: null, projects: [] }),
        'GET /v1/health': () => jsonResponse({ status: 'ok' }),
        'GET /v1/approvals': () => jsonResponse({ pending: decided ? [] : [{ ...pending, thread_id: 'thr-1', mode: 'act', age_seconds: 1 }] }),
        'GET /v1/threads/thr-1': () =>
          jsonResponse({
            thread_id: 'thr-1',
            messages: [
              { id: 'u1', sender: 'user', content: 'Scarica Uno', timestamp: '10:00' },
              decided
                ? { id: 'm1', sender: 'assistant', content: 'Scaricato.', timestamp: '10:02' }
                : {
                    id: 'm1',
                    sender: 'assistant',
                    content: TECHNICAL,
                    timestamp: '10:01',
                    approval_required: true,
                    request_id: 'apr_1',
                    approval_state: { request_id: 'apr_1', status: 'pending', question: 'Scarico «Uno»?' },
                  },
            ],
          }),
        'GET /v1/automations': () => jsonResponse([]),
        'GET /v1/automations/runs': () => jsonResponse([]),
        'GET /v1/automations/approvals': () => jsonResponse(decided ? [] : [pending]),
        'GET /v1/automations/templates': () => jsonResponse([]),
        'GET /v1/automations/scheduler/jobs': () => jsonResponse({ running: true, jobs: [] }),
        'POST /v1/automations/runs/thr-1/approvals/apr_1/resolve': () => {
          decided = true;
          return jsonResponse({ request_id: 'apr_1', status: 'approved', resumed: true, thread_id: 'thr-1' });
        },
        'GET /v1/threads/thr-1/stream': () =>
          sseResponse([{ type: 'final', response: { mode: 'act', response: 'Scaricato.' }, replaces_message_id: 'm1' }, '[DONE]']),
      },
    );
    window.history.replaceState(null, '', '/c/thr-1');
    render(<App />);
    await screen.findByTestId('approval-question');

    const views = () => within(screen.getByRole('navigation', { name: 'Viste' }));
    fireEvent.click(views().getByRole('link', { name: 'Automazioni' }));
    fireEvent.click(await screen.findByRole('button', { name: /Approvazioni in attesa/ }));
    fireEvent.click(await screen.findByRole('button', { name: 'Approva ed Esegui' }));
    // La chat aperta si aggancia al turno che riparte, senza tornarci
    await waitFor(() => expect(requests.some((r) => r.path === '/v1/threads/thr-1/stream')).toBe(true));

    fireEvent.click(views().getByRole('link', { name: 'Chat' }));
    await screen.findByText('Scaricato.');
    expect(screen.queryByTestId('approval-question')).toBeNull();
    expect(screen.queryByTestId('approval-decided')).toBeNull();
    expect(screen.queryByRole('button', { name: 'Sì' })).toBeNull();
  });
});
