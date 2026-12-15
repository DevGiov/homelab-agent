// Anteprima degli artefatti (W24): funzioni pure per i formati che il browser non mostra da solo.

/**
 * La policy della pagina in anteprima. Niente rete (nessun fetch, WebSocket, form, frame o `<base>`), niente file
 * esterni: la pagina vive di ciò che contiene (script e stili inline, immagini, font e media come `data:` o `blob:`).
 */
export const PREVIEW_CSP = [
  "default-src 'none'",
  "script-src 'unsafe-inline'",
  "style-src 'unsafe-inline'",
  'img-src data: blob:',
  'font-src data:',
  'media-src data: blob:',
  "connect-src 'none'",
  "frame-src 'none'",
  "form-action 'none'",
  "base-uri 'none'",
].join('; ');

/**
 * L'attributo `sandbox` del frame dell'anteprima: solo gli script. Senza `allow-same-origin` il frame ha un'origine
 * opaca (non legge cookie, storage né la pagina dell'app); senza `allow-top-navigation`, `allow-popups`, `allow-forms`
 * e `allow-modals` non può spostare la pagina, aprire finestre, inviare form o aprire alert.
 */
export const PREVIEW_SANDBOX = 'allow-scripts';

const CSP_META = `<meta http-equiv="Content-Security-Policy" content="${PREVIEW_CSP}">`;

/**
 * Il documento del frame: la policy è il primo elemento di `<head>`, davanti a tutto ciò che scrive l'artefatto. Il
 * documento lo apre il codice (`<!doctype html><html><head>` + meta) e il testo dell'artefatto viene dopo: il parser HTML
 * ignora il secondo doctype, `<html>` e `<head>` e ne unisce gli attributi, quindi non c'è un testo che possa mettersi
 * prima della policy (un commento con "<head>" dentro, per esempio, inganna un'espressione regolare ma non il parser).
 */
export function previewDocument(html: string): string {
  return `<!doctype html><html><head>${CSP_META}${html}`;
}

/** L'SVG come immagine (`data:`): dentro un `<img>` il browser non esegue gli script del file e non lo mette nella pagina. */
export function svgDataUrl(svg: string): string {
  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
}

/** JSON indentato; `null` se il testo non è JSON valido. */
export function prettyJson(text: string): string | null {
  try {
    return JSON.stringify(JSON.parse(text), null, 2);
  } catch {
    return null;
  }
}

/** Righe di un CSV (virgolette, virgole e a capo dentro le virgolette; `;` o tab se la prima riga non ha virgole). */
export function parseCsv(text: string): string[][] {
  const firstLine = text.split(/\r?\n/, 1)[0] ?? '';
  const delimiter = firstLine.includes(',') ? ',' : firstLine.includes(';') ? ';' : firstLine.includes('\t') ? '\t' : ',';
  const rows: string[][] = [];
  let row: string[] = [];
  let cell = '';
  let quoted = false;
  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    if (quoted) {
      if (ch === '"' && text[i + 1] === '"') {
        cell += '"';
        i++;
      } else if (ch === '"') quoted = false;
      else cell += ch;
    } else if (ch === '"' && cell === '') quoted = true;
    else if (ch === delimiter) {
      row.push(cell);
      cell = '';
    } else if (ch === '\n' || ch === '\r') {
      if (ch === '\r' && text[i + 1] === '\n') i++;
      row.push(cell);
      rows.push(row);
      row = [];
      cell = '';
    } else cell += ch;
  }
  if (cell !== '' || row.length > 0) {
    row.push(cell);
    rows.push(row);
  }
  return rows;
}
