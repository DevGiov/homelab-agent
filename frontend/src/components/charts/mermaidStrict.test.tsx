// Con il vero Mermaid (jsdom non misura il testo: due funzioni di misura finte bastano): una direttiva `click` e del
// codice nelle etichette non devono lasciare script, gestori di eventi né link javascript: nella pagina.
import { cleanup, render, screen } from '@testing-library/react';
import { afterAll, afterEach, beforeAll, describe, expect, it } from 'vitest';
import { MarkdownRenderer } from '../MarkdownRenderer';
import { resetDiagrams } from './mermaidRender';

// Il primo disegno carica Mermaid e i moduli del diagramma: più dei mille millisecondi di attesa di Testing Library
const SLOW = { timeout: 15_000 };

const proto = SVGElement.prototype as unknown as Record<string, unknown>;
const saved = { getBBox: proto.getBBox, getComputedTextLength: proto.getComputedTextLength };

beforeAll(() => {
  proto.getBBox = () => ({ x: 0, y: 0, width: 50, height: 20 });
  proto.getComputedTextLength = () => 50;
});
afterAll(() => {
  proto.getBBox = saved.getBBox;
  proto.getComputedTextLength = saved.getComputedTextLength;
});
afterEach(() => {
  cleanup();
  resetDiagrams();
});

function expectNothingActive(root: HTMLElement) {
  expect(root.querySelector('script, iframe, object, embed, img')).toBeNull();
  expect(root.innerHTML).not.toMatch(/javascript:/i);
  for (const el of root.querySelectorAll('*')) {
    expect([...el.attributes].filter((a) => a.name.toLowerCase().startsWith('on'))).toEqual([]);
    for (const name of ['href', 'xlink:href']) expect(el.getAttribute(name) ?? '').not.toMatch(/^\s*javascript:/i);
  }
}

describe('Mermaid reale in modalità strict', { timeout: 30_000 }, () => {
  it('un diagramma con direttive click e codice nelle etichette si disegna senza nulla di attivo', async () => {
    const code = [
      'flowchart TD',
      '  A["<script>alert(1)</script> <img src=x onerror=alert(2)>"] --> B[Fine]',
      '  click A "javascript:alert(3)"',
      '  click B call alert(4)',
      '  C["<a href=\'javascript:alert(5)\'>link</a>"] --> B',
      '  click C href "javascript:alert(6)" "titolo"',
    ].join('\n');
    const { container } = render(<MarkdownRenderer content={'```mermaid\n' + code + '\n```'} />);
    const diagram = await screen.findByRole('img', { name: 'Diagramma' }, SLOW);
    expect(diagram.querySelector('svg')).not.toBeNull();
    expectNothingActive(container);
  });

  it('una direttiva init non può abbassare il livello di sicurezza', async () => {
    const code = ['%%{init: {"securityLevel": "loose", "htmlLabels": true}}%%', 'flowchart TD', '  A["<img src=x onerror=alert(1)>"] --> B', '  click A "javascript:alert(2)"'].join('\n');
    const { container } = render(<MarkdownRenderer content={'```mermaid\n' + code + '\n```'} />);
    await screen.findByRole('img', { name: 'Diagramma' }, SLOW);
    expectNothingActive(container);
  });

  it('una direttiva init non può allentare la pulizia delle etichette né caricare CSS', async () => {
    const code = [
      '%%{init: {"dompurifyConfig": {"ADD_TAGS": ["script"], "ADD_ATTR": ["onerror"]}, "themeCSS": ".node{background:url(https://esempio.invalid/x.png)}"}}%%',
      'flowchart TD',
      '  A["<script>alert(1)</script><b onclick=alert(2)>x</b>"] --> B',
    ].join('\n');
    const { container } = render(<MarkdownRenderer content={'```mermaid\n' + code + '\n```'} />);
    await screen.findByRole('img', { name: 'Diagramma' }, SLOW);
    expectNothingActive(container);
    expect(container.innerHTML).not.toContain('esempio.invalid');
  });

  it('classDef e style con url() esterni non entrano nel diagramma (Mermaid li rifiuta: resta il codice)', async () => {
    const code = ['flowchart TD', '  A[Uno] --> B[Due]', '  classDef evil fill:url(https://esempio.invalid/f.svg#p)', '  class A evil'].join('\n');
    const { container } = render(<MarkdownRenderer content={'```mermaid\n' + code + '\n```'} />);
    expect((await screen.findByRole('note', {}, SLOW)).textContent).toContain('Diagramma non valido');
    expect(container.querySelector('svg')?.innerHTML ?? '').not.toContain('esempio.invalid');
    expectNothingActive(container);
  });

  it('un diagramma di sequenza valido si disegna', async () => {
    render(<MarkdownRenderer content={'```mermaid\nsequenceDiagram\n  Alice->>Bob: Ciao\n```'} />);
    const diagram = await screen.findByRole('img', { name: 'Diagramma' }, SLOW);
    expect(diagram.textContent).toContain('Alice');
  });

  it('un errore di sintassi ripiega sul codice con la nota', async () => {
    const { container } = render(<MarkdownRenderer content={'```mermaid\nflowchart TD\n  A -->\n  ??? [\n```'} />);
    expect((await screen.findByRole('note', {}, SLOW)).textContent).toContain('Diagramma non valido');
    expect(container.querySelector('code')).not.toBeNull();
  });
});
