import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { AutomationArtifact } from '../../../api/artifacts';
import { jsonResponse, mockBackend } from '../../../test/backend';
import { ArtifactsView } from './ArtifactsView';

const base = { run_id: 'x', type: 'report', mime_type: 'text/markdown', is_preserved: false, is_favorite: false, created_at: new Date().toISOString(), size: 10 };
const fromChat: AutomationArtifact = {
  ...base, artifact_id: 'art_chat', name: 'NEON DRIFT', title: 'NEON DRIFT', mime_type: 'text/html', storage_uri: '/d/art_chat_neon.html',
  run_id: 'manual_or_direct', source: 'chat', thread_id: 'thread_77', task_id: null, automation_name: 'System Manual Actions',
};
const fromAutomation: AutomationArtifact = {
  ...base, artifact_id: 'art_auto', name: 'Briefing', title: 'Briefing', storage_uri: '/d/art_auto.md', run_id: 'run_1',
  source: 'automation', thread_id: null, task_id: null, automation_id: 'daily', automation_name: 'Briefing mattutino',
};
const GAME = '<!doctype html><html><head></head><body><canvas></canvas></body></html>';

const setup = () =>
  mockBackend(
    {
      'GET /v1/automations/artifacts': (req) => {
        const source = new URLSearchParams(req.search).get('source');
        return jsonResponse([fromChat, fromAutomation].filter((a) => !source || a.source === source));
      },
    },
    [[/artifacts\/art_(chat|auto)$/, (req) => jsonResponse({ ...(req.path.endsWith('chat') ? fromChat : fromAutomation), content: req.path.endsWith('chat') ? GAME : '# Titolo' })]],
  );

beforeEach(() => {
  Object.defineProperty(window, 'innerWidth', { configurable: true, value: 1200 });
  window.history.replaceState(null, '', '/automazioni');
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe('ArtifactsView, W24', () => {
  it('il filtro Tutti / Da chat / Da automazioni chiede al backend l’origine giusta', async () => {
    const { requests } = setup();
    render(<ArtifactsView onFeedback={() => {}} />);
    await screen.findByText('NEON DRIFT');
    expect(screen.getByText('Briefing')).toBeTruthy();
    const listCalls = () => requests.filter((r) => r.path === '/v1/automations/artifacts');
    expect(new URLSearchParams(listCalls().at(-1)!.search).get('source')).toBeNull();

    const group = screen.getByRole('group', { name: 'Origine degli artefatti' });
    expect(within(group).getAllByRole('button').map((b) => b.textContent)).toEqual(['Tutti', 'Da chat', 'Da automazioni']);

    fireEvent.click(within(group).getByRole('button', { name: 'Da chat' }));
    await waitFor(() => expect(new URLSearchParams(listCalls().at(-1)!.search).get('source')).toBe('chat'));
    await waitFor(() => expect(screen.queryByText('Briefing', { selector: 'span' })).toBeNull());
    expect(within(group).getByRole('button', { name: 'Da chat' }).getAttribute('aria-pressed')).toBe('true');

    fireEvent.click(within(group).getByRole('button', { name: 'Da automazioni' }));
    await waitFor(() => expect(new URLSearchParams(listCalls().at(-1)!.search).get('source')).toBe('automation'));
    // Nell'elenco (il dettaglio resta sull'artefatto già aperto)
    await waitFor(() => expect(screen.queryByText('NEON DRIFT', { selector: 'span' })).toBeNull());
  });

  it('un artefatto di chat ha il link “Apri la conversazione”; uno di automazione no', async () => {
    setup();
    render(<ArtifactsView initialArtifactId="art_chat" onFeedback={() => {}} />);
    const link = await screen.findByRole('link', { name: /Apri la conversazione/ });
    expect(link.getAttribute('href')).toBe('/c/thread_77');
    await act(async () => {
      fireEvent.click(link);
    });
    expect(window.location.pathname).toBe('/c/thread_77');

    cleanup();
    setup();
    render(<ArtifactsView initialArtifactId="art_auto" onFeedback={() => {}} />);
    await screen.findByRole('heading', { name: 'Briefing' });
    expect(screen.queryByRole('link', { name: /Apri la conversazione/ })).toBeNull();
  });

  it('il dettaglio di un artefatto HTML lo mostra nel frame isolato, non come Markdown', async () => {
    setup();
    const { container } = render(<ArtifactsView initialArtifactId="art_chat" onFeedback={() => {}} />);
    await waitFor(() => expect(container.querySelector('iframe')).toBeTruthy());
    expect(container.querySelector('iframe')!.getAttribute('sandbox')).toBe('allow-scripts');
    expect(container.querySelector('canvas')).toBeNull();
  });

  it('un artefatto Markdown di automazione resta reso come Markdown', async () => {
    setup();
    const { container } = render(<ArtifactsView initialArtifactId="art_auto" onFeedback={() => {}} />);
    await waitFor(() => expect(screen.getAllByRole('heading', { name: 'Titolo' }).length).toBeGreaterThan(0));
    expect(container.querySelector('iframe')).toBeNull();
  });

  it('nell’elenco un artefatto di chat porta l’etichetta “Da chat”, non il nome dell’automazione di sistema', async () => {
    setup();
    render(<ArtifactsView onFeedback={() => {}} />);
    await screen.findByText('NEON DRIFT');
    expect(screen.queryByText('System Manual Actions')).toBeNull();
    expect(screen.getAllByText('Da chat').length).toBeGreaterThan(0);
  });
});
