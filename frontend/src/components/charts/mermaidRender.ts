// Disegno dei diagrammi Mermaid. Mermaid pesa centinaia di kB: si carica con un import dinamico solo quando nella
// risposta compare un blocco `mermaid`. Il testo del diagramma lo scrive il modello (o chi ha influenzato la risposta):
// è un dato non attendibile, quindi
//   1. Mermaid gira con `securityLevel: 'strict'` (le etichette passano da DOMPurify, i `click` sono disattivati) e senza
//      etichette HTML. Una direttiva `%%{init}%%` scritta nel diagramma non può cambiare queste impostazioni né quelle che
//      allentano la pulizia o caricano risorse: sono nell'elenco `secure` (quello di Mermaid più `htmlLabels`,
//      `dompurifyConfig` e `themeCSS`, che di suo non ci sono);
//   2. dell'SVG restituito entra nella pagina solo ciò che resta dopo `sanitizeSvg`, anche se Mermaid lo ha già ripulito.

import type { MermaidConfig } from 'mermaid';

export type MermaidThemeKey = 'dark' | 'light';
export type DiagramResult = { svg: string } | { error: string };

export const MERMAID_CONFIG: MermaidConfig = {
  startOnLoad: false,
  securityLevel: 'strict',
  htmlLabels: false,
  suppressErrorRendering: true,
  logLevel: 'fatal',
  maxTextSize: 20_000,
  maxEdges: 200,
  secure: ['secure', 'securityLevel', 'startOnLoad', 'maxTextSize', 'suppressErrorRendering', 'maxEdges', 'htmlLabels', 'dompurifyConfig', 'themeCSS'],
  fontFamily: 'ui-sans-serif, system-ui, sans-serif',
};

const CACHE_LIMIT = 60;
const cache = new Map<string, DiagramResult>();
const pending = new Map<string, Promise<DiagramResult>>();
let counter = 0;
let activeTheme: MermaidThemeKey | null = null;

const keyOf = (code: string, theme: MermaidThemeKey) => `${theme}\u0000${code}`;

/** Il risultato già calcolato per questo testo e tema (anche un errore), o undefined. */
export function peekDiagram(code: string, theme: MermaidThemeKey): DiagramResult | undefined {
  return cache.get(keyOf(code, theme));
}

/** Per i test: svuota la cache e la configurazione. */
export function resetDiagrams(): void {
  cache.clear();
  pending.clear();
  activeTheme = null;
  counter = 0;
}

const URL_ATTRS = new Set(['href', 'xlink:href', 'src', 'action', 'formaction']);
const FORBIDDEN = 'script, iframe, object, embed, link, meta, base, form, audio, video, img';

/** Il valore di un URL come lo legge il browser: senza spazi né caratteri di controllo, in minuscolo. */
const normalized = (value: string) => [...value].filter((c) => c.charCodeAt(0) > 32).join('').toLowerCase();

/** Un link che l'utente apre con un clic: indirizzi web e posta. */
const isSafeLink = (value: string) =>
  value.startsWith('#') || value.startsWith('https://') || value.startsWith('http://') || value.startsWith('mailto:');

/**
 * Il CSS del diagramma senza nulla da caricare: via `@import`, e ogni `url(...)` che non punta a un elemento dello
 * stesso SVG (`url(#id)`, usato per frecce e gradienti) diventa `none`. Un'immagine, un font o un foglio esterno si
 * caricherebbero da soli e porterebbero fuori quello che c'è nell'indirizzo.
 */
export function sanitizeCss(css: string): string {
  return css
    .replace(/@import[^;]*;?/gi, '')
    .replace(/url\(\s*(['"]?)(.*?)\1\s*\)/gi, (match, _quote, target: string) => (normalized(target).startsWith('#') ? match : 'none'));
}

/**
 * Toglie da un SVG quello che può eseguire codice o portare fuori dalla pagina: elementi attivi, attributi `on*`, URL non
 * sicuri. Un indirizzo esterno resta solo su un link `<a>`, che si apre con un clic; `<image>`, `<use>` e gli altri
 * tengono solo i riferimenti interni (`#id`), perché caricherebbero la risorsa da soli. Nel CSS restano solo `url(#id)`.
 */
export function sanitizeSvg(svg: string): string {
  const template = document.createElement('template'); // il contenuto di un template è inerte: niente script né caricamenti
  template.innerHTML = svg;
  const root = template.content;
  root.querySelectorAll(FORBIDDEN).forEach((el) => el.remove());
  root.querySelectorAll('style').forEach((el) => {
    el.textContent = sanitizeCss(el.textContent ?? '');
  });
  root.querySelectorAll('*').forEach((el) => {
    const isLink = el.localName.toLowerCase() === 'a';
    for (const attr of [...el.attributes]) {
      const name = attr.name.toLowerCase();
      if (name.startsWith('on')) el.removeAttribute(attr.name);
      else if (name === 'style') el.setAttribute(attr.name, sanitizeCss(attr.value));
      else if (URL_ATTRS.has(name)) {
        const value = normalized(attr.value);
        if (!(isLink ? isSafeLink(value) : value.startsWith('#'))) el.removeAttribute(attr.name);
      }
    }
  });
  return template.innerHTML;
}

let mermaidModule: Promise<typeof import('mermaid').default> | null = null;

/** Un solo import dinamico per tutti i diagrammi della pagina. */
function loadMermaid() {
  mermaidModule ??= import('mermaid').then((m) => m.default);
  mermaidModule.catch(() => (mermaidModule = null)); // un caricamento fallito (rete) si può ritentare
  return mermaidModule;
}

async function render(code: string, theme: MermaidThemeKey): Promise<DiagramResult> {
  const mermaid = await loadMermaid();
  if (activeTheme !== theme) {
    mermaid.initialize({ ...MERMAID_CONFIG, theme: theme === 'dark' ? 'dark' : 'default' });
    activeTheme = theme;
  }
  const id = `mermaid-diagram-${++counter}`;
  try {
    const { svg } = await mermaid.render(id, code);
    return { svg: sanitizeSvg(svg) };
  } catch (error) {
    // Con suppressErrorRendering Mermaid non lascia nulla nella pagina; per sicurezza si toglie ciò che avesse creato
    document.getElementById(id)?.remove();
    document.getElementById(`d${id}`)?.remove();
    return { error: error instanceof Error ? error.message : String(error) };
  }
}

/** Disegna il diagramma una volta sola per testo e tema: chi lo chiede di nuovo (anche durante lo streaming del resto della risposta) riceve il risultato già pronto. */
export function renderDiagram(code: string, theme: MermaidThemeKey): Promise<DiagramResult> {
  const key = keyOf(code, theme);
  const done = cache.get(key);
  if (done) return Promise.resolve(done);
  let request = pending.get(key);
  if (!request) {
    request = render(code, theme).then((result) => {
      pending.delete(key);
      cache.set(key, result);
      if (cache.size > CACHE_LIMIT) cache.delete(cache.keys().next().value as string);
      return result;
    });
    pending.set(key, request);
  }
  return request;
}
