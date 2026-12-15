import { describe, expect, it } from 'vitest';
import { parseCsv, prettyJson, PREVIEW_CSP, PREVIEW_SANDBOX, previewDocument, svgDataUrl } from './artifactPreview';

const parse = (html: string) => new DOMParser().parseFromString(previewDocument(html), 'text/html');

describe('previewDocument', () => {
  const GAME = '<!doctype html><html lang="it"><head><meta charset="utf-8"><title>Gioco</title></head><body><canvas id="c"></canvas><script>window.x = 1</script></body></html>';

  it('la policy è il primo elemento di <head>, davanti a tutto ciò che scrive l’artefatto', () => {
    const doc = parse(GAME);
    const first = doc.head.firstElementChild!;
    expect(first.tagName).toBe('META');
    expect(first.getAttribute('http-equiv')).toBe('Content-Security-Policy');
    expect(first.getAttribute('content')).toBe(PREVIEW_CSP);
    // Il resto del documento c'è: la pagina dell'artefatto è intera
    expect(doc.title).toBe('Gioco');
    expect(doc.getElementById('c')).toBeTruthy();
    expect(doc.documentElement.getAttribute('lang')).toBe('it');
  });

  it('vale anche per un frammento senza <head> né <html>', () => {
    const doc = parse('<h1>Ciao</h1><script>1</script>');
    expect(doc.head.firstElementChild?.getAttribute('http-equiv')).toBe('Content-Security-Policy');
    expect(doc.body.querySelector('h1')?.textContent).toBe('Ciao');
  });

  it('un commento o uno script con "<head>" dentro non sposta la policy (un\'espressione regolare ci cadrebbe)', () => {
    const doc = parse('<!-- <head> --><script>var s = "<head>";</script><body>x</body>');
    expect(doc.head.firstElementChild?.getAttribute('http-equiv')).toBe('Content-Security-Policy');
  });

  it('la policy vieta la rete e tutto ciò che non è inline', () => {
    expect(PREVIEW_CSP).toBe(
      "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; font-src data:; media-src data: blob:; connect-src 'none'; frame-src 'none'; form-action 'none'; base-uri 'none'",
    );
  });

  it('il sandbox ha solo allow-scripts', () => {
    expect(PREVIEW_SANDBOX).toBe('allow-scripts');
  });
});

describe('svgDataUrl', () => {
  it('è un data URL che codifica l’SVG, senza markup grezzo', () => {
    const url = svgDataUrl('<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>');
    expect(url.startsWith('data:image/svg+xml;charset=utf-8,')).toBe(true);
    expect(url).not.toContain('<');
    expect(decodeURIComponent(url.split(',')[1])).toContain('<script>');
  });
});

describe('prettyJson', () => {
  it('indenta un JSON valido e dà null per uno non valido', () => {
    expect(prettyJson('{"a":[1,2],"b":{"c":null}}')).toBe('{\n  "a": [\n    1,\n    2\n  ],\n  "b": {\n    "c": null\n  }\n}');
    expect(prettyJson('{non json')).toBeNull();
  });
});

describe('parseCsv', () => {
  it('righe, virgolette, virgole e a capo dentro le virgolette', () => {
    expect(parseCsv('nome,nota\nAnna,"ciao, mondo"\nLuca,"a ""b""\nc"\n')).toEqual([
      ['nome', 'nota'],
      ['Anna', 'ciao, mondo'],
      ['Luca', 'a "b"\nc'],
    ]);
  });
  it('accetta CRLF e il punto e virgola come separatore', () => {
    expect(parseCsv('a;b\r\n1;2\r\n')).toEqual([
      ['a', 'b'],
      ['1', '2'],
    ]);
  });
});
