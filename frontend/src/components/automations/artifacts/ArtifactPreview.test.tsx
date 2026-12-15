import { cleanup, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import { PREVIEW_CSP } from '../../../utils/artifactPreview';
import { ArtifactPreview, CSV_ROW_CAP, ISOLATION_NOTE } from './ArtifactPreview';

afterEach(cleanup);

const art = (name: string, content: string, mime_type?: string) => ({ name, storage_uri: `/data/artifacts/art_1_${name}`, mime_type, content });

describe('ArtifactPreview, HTML', () => {
  const html = '<!doctype html><html><head><title>Neon</title></head><body><canvas></canvas><script>1</script></body></html>';

  it('gira in un iframe con sandbox="allow-scripts" e nient’altro', () => {
    const { container } = render(<ArtifactPreview artifact={art('gioco.html', html, 'text/html')} />);
    const frame = container.querySelector('iframe')!;
    expect(frame.getAttribute('sandbox')).toBe('allow-scripts');
    const tokens = frame.getAttribute('sandbox')!.split(/\s+/);
    expect(tokens).toEqual(['allow-scripts']);
    for (const token of ['allow-same-origin', 'allow-top-navigation', 'allow-popups', 'allow-forms', 'allow-modals']) {
      expect(tokens).not.toContain(token);
    }
    // Nessun src: il documento è nella pagina (srcdoc), senza richieste né URL dell'app
    expect(frame.getAttribute('src')).toBeNull();
    expect(frame.hasAttribute('allow')).toBe(false);
  });

  it('il srcdoc ha la policy come primo elemento di <head>, e il gioco dopo', () => {
    const { container } = render(<ArtifactPreview artifact={art('gioco.html', html, 'text/html')} />);
    const srcdoc = container.querySelector('iframe')!.getAttribute('srcdoc')!;
    const doc = new DOMParser().parseFromString(srcdoc, 'text/html');
    const first = doc.head.firstElementChild!;
    expect(first.getAttribute('http-equiv')).toBe('Content-Security-Policy');
    expect(first.getAttribute('content')).toBe(PREVIEW_CSP);
    expect(doc.title).toBe('Neon');
    expect(doc.querySelector('canvas')).toBeTruthy();
  });

  it('un vecchio artefatto HTML con MIME text/plain si mostra comunque come pagina isolata', () => {
    const { container } = render(<ArtifactPreview artifact={art('gioco.html', html, 'text/plain')} />);
    expect(container.querySelector('iframe')).toBeTruthy();
  });

  it('dice che l’anteprima è isolata', () => {
    render(<ArtifactPreview artifact={art('gioco.html', html)} />);
    expect(screen.getByTestId('preview-isolation-note').textContent).toBe("Anteprima isolata: nessun accesso alla rete né all'app");
    expect(ISOLATION_NOTE).toBe("Anteprima isolata: nessun accesso alla rete né all'app");
  });

  it('il codice dell’artefatto non entra nel DOM della pagina', () => {
    const { container } = render(<ArtifactPreview artifact={art('gioco.html', html)} />);
    expect(container.querySelector('canvas')).toBeNull();
    expect(container.querySelector('script')).toBeNull();
  });
});

describe('ArtifactPreview, altri formati', () => {
  it('Markdown: reso con il renderer (titolo e lista)', () => {
    render(<ArtifactPreview artifact={art('nota.md', '# Titolo\n\n- uno\n- due')} />);
    expect(screen.getByRole('heading', { name: 'Titolo' })).toBeTruthy();
    expect(screen.getAllByRole('listitem')).toHaveLength(2);
  });

  it('JSON: indentato', () => {
    const { container } = render(<ArtifactPreview artifact={art('dati.json', '{"a":[1,2]}')} />);
    expect(container.querySelector('pre')!.textContent).toBe('{\n  "a": [\n    1,\n    2\n  ]\n}');
  });

  it('JSON non valido: avviso e testo com’è', () => {
    const { container } = render(<ArtifactPreview artifact={art('dati.json', '{rotto')} />);
    expect(screen.getByText(/non è un JSON valido/)).toBeTruthy();
    expect(container.querySelector('pre')!.textContent).toBe('{rotto');
  });

  it('CSV: tabella con intestazione e righe', () => {
    render(<ArtifactPreview artifact={art('t.csv', 'nome,voto\nAnna,"8,5"\nLuca,7')} />);
    const table = screen.getByRole('table');
    expect(within(table).getAllByRole('columnheader').map((c) => c.textContent)).toEqual(['nome', 'voto']);
    const rows = within(table).getAllByRole('row');
    expect(rows).toHaveLength(3);
    expect(within(rows[1]).getAllByRole('cell').map((c) => c.textContent)).toEqual(['Anna', '8,5']);
  });

  it('CSV lungo: mostra un numero limitato di righe e lo dice', () => {
    const lines = ['n'];
    for (let i = 0; i < CSV_ROW_CAP + 50; i++) lines.push(String(i));
    render(<ArtifactPreview artifact={art('t.csv', lines.join('\n'))} />);
    expect(screen.getAllByRole('row')).toHaveLength(CSV_ROW_CAP + 1);
    expect(screen.getByText(`Mostro le prime ${CSV_ROW_CAP} righe di ${CSV_ROW_CAP + 50}: il file intero si scarica.`)).toBeTruthy();
  });

  it('SVG: un’immagine da data URL, mai markup nella pagina', () => {
    const svg = '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><script>alert(1)</script><circle r="4"/></svg>';
    const { container } = render(<ArtifactPreview artifact={art('logo.svg', svg, 'image/svg+xml')} />);
    const img = container.querySelector('img')!;
    expect(img.getAttribute('src')!.startsWith('data:image/svg+xml')).toBe(true);
    expect(container.querySelector('svg')).toBeNull();
    expect(container.querySelector('script')).toBeNull();
    expect(container.querySelector('iframe')).toBeNull();
  });

  it('altro testo: preformattato, senza interpretare il Markdown', () => {
    const { container } = render(<ArtifactPreview artifact={art('script.py', '# non un titolo\nprint(1)', 'text/x-python')} />);
    expect(container.querySelector('pre')!.textContent).toBe('# non un titolo\nprint(1)');
    expect(screen.queryByRole('heading')).toBeNull();
  });

  it('senza contenuto lo dice', () => {
    render(<ArtifactPreview artifact={art('vuoto.md', '  ')} />);
    expect(screen.getByText(/Nessun contenuto/)).toBeTruthy();
  });
});
