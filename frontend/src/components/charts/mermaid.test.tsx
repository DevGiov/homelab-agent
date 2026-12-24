import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

// Mermaid finto: il test controlla quando viene caricato, con quali impostazioni e quante volte disegna.
// Il modulo si importa una volta per file: i due test sul caricamento stanno in ordine e prima di ogni altro che disegna
const mocks = vi.hoisted(() => ({
  loaded: vi.fn(),
  initialize: vi.fn(),
  render: vi.fn(),
}));
vi.mock('mermaid', () => {
  mocks.loaded();
  return { default: { initialize: mocks.initialize, render: mocks.render } };
});

import { MarkdownRenderer } from '../MarkdownRenderer';
import { MERMAID_CONFIG, renderDiagram, resetDiagrams, sanitizeCss, sanitizeSvg } from './mermaidRender';

// I componenti caricati a parte si importano qui: la loro prima trasformazione, lenta sotto carico, non conta nelle attese
import './ChartBlock';
import './MermaidDiagram';

const diagram = (body = 'flowchart TD\n  A --> B') => '```mermaid\n' + body + '\n```';
const SVG = '<svg xmlns="http://www.w3.org/2000/svg"><g><text>nodo</text></g></svg>';

beforeEach(() => {
  resetDiagrams();
  mocks.loaded.mockClear();
  mocks.initialize.mockReset();
  mocks.render.mockReset();
  mocks.render.mockResolvedValue({ svg: SVG });
  document.body.classList.remove('dark');
});
afterEach(cleanup);

describe('Mermaid: caricamento', () => {
  it('non si carica finché la risposta non ha un blocco mermaid', async () => {
    render(<MarkdownRenderer content={'Testo\n\n```bash\nls\n```\n\n```chart\n{"type":"x"}\n```'} />);
    await screen.findByRole('note');
    expect(mocks.loaded).not.toHaveBeenCalled();
  });

  it('si carica (una volta) quando compare un blocco mermaid e il diagramma entra nella pagina', async () => {
    const { container } = render(<MarkdownRenderer content={diagram()} />);
    expect(await screen.findByRole('img', { name: 'Diagramma' })).toBeTruthy();
    expect(mocks.loaded).toHaveBeenCalledTimes(1);
    expect(container.querySelector('svg text')?.textContent).toBe('nodo');
  });

  it('mentre il recinto è aperto (streaming) mostra il codice e non carica né disegna nulla', async () => {
    const { container } = render(<MarkdownRenderer content={'```mermaid\nflowchart TD\n  A --> B'} />);
    expect(container.querySelector('code')?.textContent).toContain('A --> B');
    await new Promise((r) => setTimeout(r, 20));
    expect(mocks.loaded).not.toHaveBeenCalled();
    expect(mocks.render).not.toHaveBeenCalled();
  });
});

describe('Mermaid: impostazioni di sicurezza', () => {
  it('parte in modalità strict, senza avvio automatico, senza etichette HTML', async () => {
    render(<MarkdownRenderer content={diagram()} />);
    await screen.findByRole('img', { name: 'Diagramma' });
    expect(mocks.initialize).toHaveBeenCalledTimes(1);
    expect(mocks.initialize.mock.calls[0][0]).toMatchObject({ securityLevel: 'strict', startOnLoad: false, htmlLabels: false, suppressErrorRendering: true });
    expect(MERMAID_CONFIG.securityLevel).toBe('strict');
    // Le direttive del diagramma non possono toccare queste chiavi
    expect(mocks.initialize.mock.calls[0][0].secure).toEqual(expect.arrayContaining(['securityLevel', 'htmlLabels', 'dompurifyConfig', 'themeCSS']));
  });

  it('il tema segue l\'app: scuro con la classe dark, chiaro altrimenti', async () => {
    document.body.classList.add('dark');
    render(<MarkdownRenderer content={diagram()} />);
    await screen.findByRole('img', { name: 'Diagramma' });
    expect(mocks.initialize.mock.calls[0][0].theme).toBe('dark');
    cleanup();
    resetDiagrams();
    mocks.initialize.mockClear();
    document.body.classList.remove('dark');
    render(<MarkdownRenderer content={diagram()} />);
    await screen.findByRole('img', { name: 'Diagramma' });
    expect(mocks.initialize.mock.calls[0][0].theme).toBe('default');
  });
});

describe('Mermaid: un disegno per testo', () => {
  it('non ridisegna quando il resto della risposta continua ad arrivare', async () => {
    const block = diagram();
    const { rerender } = render(<MarkdownRenderer content={block} />);
    await screen.findByRole('img', { name: 'Diagramma' });
    for (const tail of ['\n\nUna', '\n\nUna frase', '\n\nUna frase che cresce token dopo token']) {
      rerender(<MarkdownRenderer content={block + tail} />);
    }
    expect(screen.getByRole('img', { name: 'Diagramma' })).toBeTruthy();
    expect(mocks.render).toHaveBeenCalledTimes(1);
  });

  it('due blocchi uguali si disegnano una volta; due diversi, ciascuno con il suo id', async () => {
    render(<MarkdownRenderer content={[diagram('flowchart TD\n  A --> B'), diagram('flowchart TD\n  A --> B'), diagram('sequenceDiagram\n  A->>B: ciao')].join('\n\n')} />);
    await vi.waitFor(() => expect(screen.getAllByRole('img', { name: 'Diagramma' })).toHaveLength(3), { timeout: 5000 });
    expect(mocks.render).toHaveBeenCalledTimes(2);
    const ids = mocks.render.mock.calls.map((c) => c[0]);
    expect(new Set(ids).size).toBe(2);
    for (const id of ids) expect(id).toMatch(/^mermaid-diagram-\d+$/);
  });

  it('un testo cambiato si ridisegna', async () => {
    const { rerender } = render(<MarkdownRenderer content={diagram('flowchart TD\n  A --> B')} />);
    await screen.findByRole('img', { name: 'Diagramma' });
    rerender(<MarkdownRenderer content={diagram('flowchart TD\n  A --> C')} />);
    await vi.waitFor(() => expect(mocks.render).toHaveBeenCalledTimes(2));
  });
});

describe('Mermaid: cache', () => {
  it('lo stesso testo chiesto di nuovo (anche a disegno finito) non richiama Mermaid; un altro tema sì', async () => {
    const [a, b] = await Promise.all([renderDiagram('flowchart TD\n  A --> B', 'light'), renderDiagram('flowchart TD\n  A --> B', 'light')]);
    const c = await renderDiagram('flowchart TD\n  A --> B', 'light');
    expect(a).toBe(b);
    expect(c).toBe(a);
    expect(mocks.render).toHaveBeenCalledTimes(1);
    await renderDiagram('flowchart TD\n  A --> B', 'dark');
    expect(mocks.render).toHaveBeenCalledTimes(2);
  });
});

describe('Mermaid: errori', () => {
  it('un errore di sintassi mostra il codice com\'è e una nota, senza lasciare nulla nella pagina', async () => {
    mocks.render.mockRejectedValue(new Error('Parse error on line 2'));
    const { container } = render(<MarkdownRenderer content={diagram('flowchart TD\n  A --')} />);
    expect((await screen.findByRole('note')).textContent).toBe('Diagramma non valido: ecco il codice.');
    expect(container.querySelector('code')?.textContent).toContain('A --');
    expect(screen.queryByRole('img', { name: 'Diagramma' })).toBeNull();
  });

  it('il tasto "Codice" mostra il sorgente del diagramma', async () => {
    const { container } = render(<MarkdownRenderer content={diagram()} />);
    await screen.findByRole('img', { name: 'Diagramma' });
    fireEvent.click(screen.getByRole('button', { name: 'Codice' }));
    expect(container.querySelector('code')?.textContent).toContain('A --> B');
    expect(screen.queryByRole('img', { name: 'Diagramma' })).toBeNull();
  });
});

describe('Mermaid: l\'SVG che entra nella pagina è ripulito anche se Mermaid non lo avesse fatto', () => {
  const HOSTILE =
    '<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)">' +
    '<script>alert(2)</script>' +
    '<a href="javascript:alert(3)"><text onclick="alert(4)">uno</text></a>' +
    '<a xlink:href=" JaVa\tScRiPt:alert(5)"><text>due</text></a>' +
    '<a href="https://esempio.invalid/x"><text>ok</text></a>' +
    '<foreignObject><iframe src="https://esempio.invalid"></iframe><img src=x onerror="alert(6)"><div onmouseover="alert(7)">testo</div></foreignObject>' +
    '</svg>';

  it('sanitizeSvg toglie script, attributi on*, URL javascript: ed elementi che caricano risorse', () => {
    const clean = sanitizeSvg(HOSTILE);
    const holder = document.createElement('div');
    holder.innerHTML = clean;
    expect(holder.querySelector('script, iframe, img')).toBeNull();
    expect(clean).not.toMatch(/javascript:/i);
    expect(clean).not.toMatch(/\son\w+=/i);
    expect(holder.querySelector('a[href="https://esempio.invalid/x"]')).not.toBeNull();
    expect(holder.textContent).toContain('testo');
  });

  it('sanitizeSvg non lascia nulla che carichi da fuori: CSS con url esterni, @import, image e use esterni', () => {
    const svg =
      '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink">' +
      '<style>@import url(https://esempio.invalid/a.css); @font-face{font-family:x;src:url("https://esempio.invalid/f.woff")}' +
      ' .n{background:url( \'//esempio.invalid/b.png\' )} .m{marker-end:url(#freccia)}</style>' +
      '<g style="fill:url(https://esempio.invalid/p.svg#g);stroke:red"><path marker-end="url(#freccia)"/></g>' +
      '<image href="https://esempio.invalid/i.png"/><use xlink:href="https://esempio.invalid/u.svg#x"/><use href="#interno"/>' +
      '<foreignObject><div style="background:url(https://esempio.invalid/fo.png)">etichetta</div></foreignObject>' +
      '<a href="https://esempio.invalid/link"><text>link</text></a></svg>';
    const clean = sanitizeSvg(svg);
    const holder = document.createElement('div');
    holder.innerHTML = clean;
    // L'unico indirizzo esterno che resta è quello del link, che si apre solo con un clic
    expect(clean.match(/esempio\.invalid[^"')\s]*/g)).toEqual(['esempio.invalid/link']);
    expect(clean).not.toMatch(/@import/i);
    expect(clean).toContain('url(#freccia)');
    expect(holder.textContent).toContain('etichetta'); // le etichette HTML di alcuni diagrammi restano, ripulite
    expect(holder.querySelector('use[href="#interno"]')).not.toBeNull();
    expect(holder.querySelector('g')?.getAttribute('style')).toContain('stroke:red');
  });

  it('sanitizeCss tiene i riferimenti interni e toglie quelli esterni', () => {
    expect(sanitizeCss('a{fill:url(#g)} b{fill:url(https://x.invalid/p)} c{src:url("data:font/woff;base64,AA")}')).toBe(
      'a{fill:url(#g)} b{fill:none} c{src:none}',
    );
  });

  it('un SVG ostile restituito da render non produce script né link javascript: nel DOM', async () => {
    mocks.render.mockResolvedValue({ svg: HOSTILE });
    const { container } = render(<MarkdownRenderer content={diagram()} />);
    await screen.findByRole('img', { name: 'Diagramma' });
    expect(container.querySelector('script, iframe, img')).toBeNull();
    expect(container.innerHTML).not.toMatch(/javascript:/i);
    for (const el of container.querySelectorAll('*')) {
      expect([...el.attributes].filter((a) => a.name.toLowerCase().startsWith('on'))).toEqual([]);
    }
  });
});
