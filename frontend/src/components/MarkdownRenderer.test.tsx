import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { shallowestHeading } from '../utils/headings';
import { MarkdownRenderer } from './MarkdownRenderer';
import { resetProxiedImages } from '../utils/proxiedImages';
import { jsonResponse, mockBackend } from '../test/backend';

describe('titoli del testo', () => {
  it('trova il livello più alto fuori dai blocchi di codice', () => {
    expect(shallowestHeading('testo senza titoli')).toBe(1);
    expect(shallowestHeading('## Uno\n### Due')).toBe(2);
    expect(shallowestHeading('```\n# commento nel codice\n```\n### Solo questo')).toBe(3);
  });

  it('porta il titolo più alto a h3, da qualunque livello parta il testo', () => {
    const tags = (content: string) =>
      [...render(<MarkdownRenderer content={content} />).container.querySelectorAll('h1,h2,h3,h4,h5,h6')].map((h) => h.tagName);
    expect(tags('# Uno\n\n## Due\n\n### Tre')).toEqual(['H3', 'H4', 'H5']);
    expect(tags('## Uno\n\n### Due')).toEqual(['H3', 'H4']);
    expect(tags('#### Uno\n\n###### Due')).toEqual(['H3', 'H5']);
  });

  it('rende le tabelle larghe raggiungibili da tastiera', () => {
    const { getByRole } = render(<MarkdownRenderer content={'| a | b |\n| - | - |\n| 1 | 2 |'} />);
    expect(getByRole('group', { name: 'Tabella' }).getAttribute('tabindex')).toBe('0');
  });

  it('le tabelle scorrono di lato invece di stringersi: tabella larga quanto il contenuto, celle con una larghezza minima', () => {
    const { container } = render(<MarkdownRenderer content={'| a | b | c |\n| - | - | - |\n| uno | due | tre |'} />);
    const table = container.querySelector('[role="group"]')!;
    expect(table.className).toContain('overflow-x-auto');
    const classes = container.querySelector('table')!.className.split(' ');
    expect(classes).toEqual(expect.arrayContaining(['min-w-full', 'w-max']));
    expect(classes).not.toContain('w-full');
    for (const cell of container.querySelectorAll('th, td')) {
      expect(cell.className).toContain('min-w-[7rem]');
      expect(cell.className).toContain('max-w-[22rem]');
      // Le parole si spezzano solo se non c'è altro modo: `anywhere` ridurrebbe la larghezza minima della cella a un carattere
      expect(cell.className).toContain('[overflow-wrap:break-word]');
    }
  });

  it('rende i blocchi di codice, che scorrono in orizzontale, raggiungibili da tastiera', () => {
    const { getByRole } = render(<MarkdownRenderer content={'```bash\necho una-riga-molto-lunga\n```'} />);
    const code = getByRole('group', { name: 'Codice bash' });
    expect(code.tagName).toBe('CODE');
    expect(code.getAttribute('tabindex')).toBe('0');
    expect(code.className.split(/\s+/)).toEqual(expect.arrayContaining(['block', 'overflow-x-auto']));
  });

  it('URL e parole lunghe vanno a capo: link in linea e overflow-wrap:anywhere sul testo', () => {
    const url = 'https://esempio.invalid/percorso/molto/lungo/senza/spazi';
    const { container, getByRole } = render(<MarkdownRenderer content={`[${url}](${url}) e \`codice_senza_spazi\``} />);
    expect((container.firstElementChild as HTMLElement).className.split(/\s+/)).toContain('[overflow-wrap:anywhere]');
    const link = getByRole('link', { name: url });
    expect(link.className.split(/\s+/)).not.toContain('inline-flex');
  });
});

describe('colori dei blocchi di codice', () => {
  afterEach(cleanup);

  it('fondo e testo vengono da .hljs, che segue il tema: nessuna classe di colore sul riquadro li copre', () => {
    const { getByRole } = render(<MarkdownRenderer content={'```python\nprint("ciao")\n```'} />);
    const code = getByRole('group', { name: 'Codice python' });
    const pre = code.closest('pre')!;
    for (const element of [pre, code]) {
      const classes = element.className.split(/\s+/);
      expect(classes).toContain('hljs');
      expect(classes.filter((c) => /^(bg|text)-(?!xs$|sm$|base$|left$|right$|center$)/.test(c))).toEqual([]);
    }
  });
});

describe('link agli eventi del calendario', () => {
  afterEach(() => {
    cleanup();
    window.history.replaceState(null, '', '/');
  });

  it('#event-<uid> è un link alla URL del calendario con l’evento', () => {
    const { getByRole } = render(<MarkdownRenderer content={'Ho segnato [la cena](#event-evt-42@esempio.invalid).'} />);
    const link = getByRole('link', { name: 'la cena' });
    expect(link.getAttribute('href')).toBe('/calendario?evento=evt-42%40esempio.invalid');
    expect(link.getAttribute('target')).toBeNull();
  });

  it('il clic normale porta al calendario come voce nuova della cronologia', () => {
    window.history.replaceState(null, '', '/c/thr-1');
    const { getByRole } = render(<MarkdownRenderer content={'[la cena](#event-evt-42)'} />);
    expect(fireEvent.click(getByRole('link', { name: 'la cena' }))).toBe(false);
    expect(window.location.pathname + window.location.search).toBe('/calendario?evento=evt-42');
  });

  it('con Ctrl o Cmd lo apre il browser in un’altra scheda', () => {
    window.history.replaceState(null, '', '/c/thr-1');
    const { getByRole } = render(<MarkdownRenderer content={'[la cena](#event-evt-42)'} />);
    let prevented = true;
    const observe = (e: Event) => {
      prevented = e.defaultPrevented;
      // jsdom non apre altre schede
      e.preventDefault();
    };
    document.addEventListener('click', observe);
    fireEvent.click(getByRole('link', { name: 'la cena' }), { ctrlKey: true });
    document.removeEventListener('click', observe);
    expect(prevented).toBe(false);
    expect(window.location.pathname).toBe('/c/thr-1');
  });
});

describe('immagini nella risposta', () => {
  afterEach(() => {
    cleanup();
    resetProxiedImages();
  });
  beforeEach(() => {
    URL.createObjectURL = vi.fn(() => 'blob:http://localhost/immagine-1');
    URL.revokeObjectURL = vi.fn();
  });

  it("un'immagine di un host non ammesso non si carica: il browser chiede al backend, che rifiuta, e resta il link", async () => {
    const { requests } = mockBackend({
      'GET /v1/media/image': () => jsonResponse({ detail: { code: 'host_not_allowed', message: 'no', host: 'evil.example' } }, 403),
    });
    const { container } = render(<MarkdownRenderer content={'Ecco: ![grafico](https://evil.example/p.png?d=segreto)'} />);
    const chip = await screen.findByTestId('blocked-image');
    expect(chip.getAttribute('data-reason')).toBe('host_not_allowed');
    expect(chip.textContent).toContain('Immagine esterna non caricata: grafico');
    expect(chip.textContent).toContain('evil.example non è tra gli host ammessi');
    const link = chip.querySelector('a');
    expect(link?.getAttribute('href')).toBe('https://evil.example/p.png?d=segreto');
    expect(link?.getAttribute('rel')).toContain('noopener');
    // Nessun <img> verso l'host: la sola richiesta è quella al backend, con l'indirizzo come parametro
    expect(container.querySelector('img')).toBeNull();
    expect(requests.map((r) => r.path)).toEqual(['/v1/media/image']);
    expect(new URLSearchParams(requests[0].search).get('url')).toBe('https://evil.example/p.png?d=segreto');
  });

  it("un'immagine di un host ammesso arriva dal backend e si mostra come blob della pagina", async () => {
    mockBackend({
      'GET /v1/media/image': () => new Response(new Blob([new Uint8Array([137, 80, 78, 71])], { type: 'image/png' }), { status: 200, headers: { 'Content-Type': 'image/png' } }),
    });
    const { container } = render(<MarkdownRenderer content={'![mappa](https://upload.wikimedia.org/m.png)'} />);
    await waitFor(() => expect(container.querySelector('img')).not.toBeNull());
    const img = container.querySelector('img')!;
    expect(img.getAttribute('src')).toBe('blob:http://localhost/immagine-1');
    expect(img.getAttribute('alt')).toBe('mappa');
  });

  it('la stessa immagine si chiede una volta sola, anche se la risposta si ridisegna (streaming)', async () => {
    const { requests } = mockBackend({
      'GET /v1/media/image': () => new Response(new Blob([new Uint8Array([1])], { type: 'image/png' }), { status: 200, headers: { 'Content-Type': 'image/png' } }),
    });
    const { container, rerender } = render(<MarkdownRenderer content={'![a](https://upload.wikimedia.org/a.png)'} />);
    await waitFor(() => expect(container.querySelector('img')).not.toBeNull());
    rerender(<MarkdownRenderer content={'![a](https://upload.wikimedia.org/a.png) e altro testo'} />);
    await waitFor(() => expect(container.querySelector('img')).not.toBeNull());
    expect(requests.filter((r) => r.path === '/v1/media/image')).toHaveLength(1);
  });

  it('un errore del sito si riprova al disegno dopo; un host non ammesso no', async () => {
    let calls = 0;
    mockBackend({
      'GET /v1/media/image': () => {
        calls += 1;
        return calls === 1
          ? jsonResponse({ detail: { code: 'upstream_error', message: 'Il sito ha risposto 503.' } }, 502)
          : new Response(new Blob([new Uint8Array([1])], { type: 'image/png' }), { status: 200, headers: { 'Content-Type': 'image/png' } });
      },
    });
    const first = render(<MarkdownRenderer content={'![a](https://upload.wikimedia.org/x.png)'} />);
    expect((await screen.findByTestId('blocked-image')).getAttribute('data-reason')).toBe('upstream_error');
    first.unmount();
    const second = render(<MarkdownRenderer content={'![a](https://upload.wikimedia.org/x.png)'} />);
    await waitFor(() => expect(second.container.querySelector('img')).not.toBeNull());
    expect(calls).toBe(2);
  });

  it("carica un'immagine dello stesso host senza passare dal backend", () => {
    const { container } = render(<MarkdownRenderer content={'![logo](/v1/media/logo.png)'} />);
    const img = container.querySelector('img');
    expect(img?.getAttribute('src')).toBe('/v1/media/logo.png');
    expect(img?.getAttribute('alt')).toBe('logo');
  });

  it("un'immagine senza schema verso un altro host non si carica né si chiede", () => {
    const { requests } = mockBackend({});
    const { container } = render(<MarkdownRenderer content={'![x](//evil.example/x.png)'} />);
    expect(container.querySelector('img')).toBeNull();
    expect(screen.getByTestId('blocked-image')).toBeTruthy();
    expect(requests).toHaveLength(0);
  });

  it('il testo già scritto resta lo stesso elemento mentre ne arriva altro', () => {
    const { container, rerender } = render(<MarkdownRenderer content={'# Titolo\n\nPrimo paragrafo.\n\n- voce\n\nSecondo'} />);
    const before = [...container.querySelectorAll('h3, p, li')];
    expect(before.length).toBeGreaterThanOrEqual(4);
    rerender(<MarkdownRenderer content={'# Titolo\n\nPrimo paragrafo.\n\n- voce\n\nSecondo paragrafo.'} />);
    expect([...container.querySelectorAll('h3, p, li')].slice(0, before.length)).toEqual(before);
    before.forEach((el) => expect(el.isConnected).toBe(true));
    expect(container.textContent).toContain('Secondo paragrafo.');
  });
});
