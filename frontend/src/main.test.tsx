import { afterEach, describe, expect, it, vi } from 'vitest';
import { jsonResponse } from './test/backend';

// Il render non aspetta /config.json: con la richiesta appesa la pagina compare lo stesso
vi.mock('./App.tsx', () => ({ default: () => <p>app montata</p> }));
vi.mock('@fontsource-variable/inter', () => ({}));
vi.mock('@fontsource-variable/jetbrains-mono', () => ({}));

afterEach(() => {
  vi.unstubAllGlobals();
  vi.resetModules();
  document.body.innerHTML = '';
});

describe('primo disegno', () => {
  it('monta l\'app senza aspettare /config.json', async () => {
    document.body.innerHTML = '<div id="root"></div>';
    const fetchMock = vi.fn((input: RequestInfo | URL) =>
      String(input) === '/config.json' ? new Promise<Response>(() => {}) : Promise.resolve(jsonResponse({})),
    );
    vi.stubGlobal('fetch', fetchMock);

    await import('./main');

    await vi.waitFor(() => expect(document.getElementById('root')!.textContent).toBe('app montata'));
    // La richiesta della configurazione è partita, e non si è chiusa: il render non dipende da lei
    expect(fetchMock).toHaveBeenCalledWith('/config.json', expect.objectContaining({ cache: 'no-store' }));
  });
});
