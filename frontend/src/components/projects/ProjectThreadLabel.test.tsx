import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import { jsonResponse, mockBackend } from '../../test/backend';
import { ProjectThreadLabel } from './ProjectThreadLabel';

const project = (slug: string, title: string, thread_id: string | null) => ({ slug, title, phase: 'plan', thread_id, code_repo: null, code_branch: null, tasks: { total: 0, active: 0 } });

const setup = (projects: unknown[] | Response) =>
  mockBackend({ 'GET /v1/projects': () => (projects instanceof Response ? projects : jsonResponse({ available: true, reason: null, repo: null, projects })) });

afterEach(() => {
  cleanup();
  window.history.replaceState(null, '', '/');
});

describe('ProjectThreadLabel', () => {
  it('nella conversazione di un progetto mostra "Progetto: <titolo>" col link alla sua pagina', async () => {
    setup([project('viaggio', 'Viaggio', 'th_v'), project('casa', 'Casa nuova', 'th_c')]);
    render(<ProjectThreadLabel threadId="th_c" />);
    const link = await screen.findByRole('link', { name: 'Progetto: Casa nuova' });
    expect(link.getAttribute('href')).toBe('/progetti/casa');
  });

  it('il clic va alla pagina del progetto senza ricaricare', async () => {
    setup([project('casa', 'Casa nuova', 'th_c')]);
    window.history.replaceState(null, '', '/c/th_c');
    render(<ProjectThreadLabel threadId="th_c" />);
    fireEvent.click(await screen.findByRole('link', { name: 'Progetto: Casa nuova' }));
    expect(window.location.pathname).toBe('/progetti/casa');
  });

  it('una conversazione qualsiasi non ha etichetta', async () => {
    const { requests } = setup([project('casa', 'Casa nuova', 'th_c'), project('senza', 'Senza', null)]);
    render(<ProjectThreadLabel threadId="th_altra" />);
    await waitFor(() => expect(requests.some((r) => r.path === '/v1/projects')).toBe(true));
    expect(screen.queryByRole('link')).toBeNull();
  });

  it('senza conversazione aperta non chiama il backend; con un errore non mostra nulla', async () => {
    const { requests } = setup([project('casa', 'Casa nuova', 'th_c')]);
    render(<ProjectThreadLabel threadId={null} />);
    expect(requests).toHaveLength(0);
    cleanup();
    setup(jsonResponse({ detail: 'boom' }, 500));
    render(<ProjectThreadLabel threadId="th_c" />);
    await new Promise((r) => setTimeout(r, 20));
    expect(screen.queryByRole('link')).toBeNull();
  });
});
