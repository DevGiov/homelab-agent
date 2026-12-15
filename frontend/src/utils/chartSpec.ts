// Specifica dei grafici nella risposta: un blocco di codice con linguaggio `chart` che contiene un piccolo JSON.
// Questo file solo valida e limita: non disegna e non esegue nulla. Documentata in frontend/README.md.
//
//   { "type": "line" | "bar" | "area" | "pie" | "scatter",
//     "title": "testo",            // opzionale
//     "x_label": "testo",          // opzionale (assi cartesiani)
//     "y_label": "testo",          // opzionale
//     "unit": "€",                 // opzionale: unità dei valori
//     "labels": ["Gen", "Feb"],    // categorie (line, bar, area, pie); non serve per scatter
//     "series": [{ "name": "Spesa", "values": [10, 12] }] }
//
// line, bar, area, pie: `values` ha un numero per etichetta. pie: una sola serie (le altre si ignorano), valori >= 0 con somma > 0.
// scatter: `values` sono coppie [x, y].

export const CHART_TYPES = ['line', 'bar', 'area', 'pie', 'scatter'] as const;
export type ChartType = (typeof CHART_TYPES)[number];

export const MAX_SERIES = 12;
/** Punti in tutto (etichette per serie, sommati): oltre si tagliano. */
export const MAX_POINTS = 5000;
export const MAX_SLICES = 24;
const MAX_TEXT = 120;
const MAX_LABEL = 60;
const MAX_SOURCE = 400_000;

export interface ChartSeries {
  name: string;
  /** Un numero per etichetta; per scatter, `[x, y]`. */
  values: number[] | [number, number][];
}

export interface ChartSpec {
  type: ChartType;
  title: string;
  xLabel: string;
  yLabel: string;
  unit: string;
  labels: string[];
  /** Per line, bar, area e pie: serie di numeri. */
  series: { name: string; values: number[] }[];
  /** Per scatter: serie di punti. */
  points: { name: string; values: [number, number][] }[];
}

export type ChartParse = { ok: true; spec: ChartSpec; notes: string[] } | { ok: false; error: string };

const fail = (error: string): ChartParse => ({ ok: false, error });

function text(value: unknown, max: number): string {
  if (typeof value === 'number' && Number.isFinite(value)) return String(value);
  if (typeof value !== 'string') return '';
  const clean = value.replace(/\s+/g, ' ').trim();
  return clean.length > max ? `${clean.slice(0, max - 1)}…` : clean;
}

const isNumber = (v: unknown): v is number => typeof v === 'number' && Number.isFinite(v);

/** Valida il testo del blocco. Mai un'eccezione: o la specifica pulita (con le note sui limiti applicati) o il motivo dell'errore. */
export function parseChartSpec(source: string): ChartParse {
  if (source.length > MAX_SOURCE) return fail('la specifica è troppo lunga');
  let raw: unknown;
  try {
    raw = JSON.parse(source);
  } catch {
    return fail('JSON non valido');
  }
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return fail('la specifica deve essere un oggetto JSON');
  const obj = raw as Record<string, unknown>;

  const type = obj.type;
  if (typeof type !== 'string' || !(CHART_TYPES as readonly string[]).includes(type)) {
    return fail(`tipo non valido (ammessi: ${CHART_TYPES.join(', ')})`);
  }
  if (!Array.isArray(obj.series) || obj.series.length === 0) return fail('serve almeno una serie');
  for (const s of obj.series) {
    if (!s || typeof s !== 'object' || Array.isArray(s) || !Array.isArray((s as { values?: unknown }).values)) {
      return fail('ogni serie ha un elenco "values"');
    }
  }

  const notes: string[] = [];
  let rawSeries = obj.series as { name?: unknown; values: unknown[] }[];
  const maxSeries = type === 'pie' ? 1 : MAX_SERIES;
  if (rawSeries.length > maxSeries) {
    notes.push(type === 'pie' ? 'La torta usa solo la prima serie.' : `Mostrate le prime ${MAX_SERIES} serie su ${rawSeries.length}.`);
    rawSeries = rawSeries.slice(0, maxSeries);
  }
  const names = rawSeries.map((s, i) => text(s.name, MAX_LABEL) || `Serie ${i + 1}`);

  const spec: ChartSpec = {
    type: type as ChartType,
    title: text(obj.title, MAX_TEXT),
    xLabel: text(obj.x_label, MAX_LABEL),
    yLabel: text(obj.y_label, MAX_LABEL),
    unit: text(obj.unit, 12),
    labels: [],
    series: [],
    points: [],
  };

  if (type === 'scatter') {
    let total = 0;
    const parsed: { name: string; values: [number, number][] }[] = [];
    for (const [i, s] of rawSeries.entries()) {
      const values: [number, number][] = [];
      for (const p of s.values) {
        if (!Array.isArray(p) || p.length !== 2 || !isNumber(p[0]) || !isNumber(p[1])) {
          return fail(`serie "${names[i]}": ogni punto è una coppia [x, y] di numeri finiti`);
        }
        values.push([p[0], p[1]]);
      }
      if (values.length === 0) return fail(`serie "${names[i]}" senza punti`);
      parsed.push({ name: names[i], values });
      total += values.length;
    }
    if (total > MAX_POINTS) {
      const each = Math.max(1, Math.floor(MAX_POINTS / parsed.length));
      for (const s of parsed) s.values = s.values.slice(0, each);
      notes.push(`Troppi punti (${total}): ne mostro al massimo ${each} per serie.`);
    }
    spec.points = parsed;
    return { ok: true, spec, notes };
  }

  if (!Array.isArray(obj.labels) || obj.labels.length === 0) return fail('servono le etichette ("labels")');
  let labels = obj.labels.map((l) => text(l, MAX_LABEL));
  if (obj.labels.some((l) => typeof l !== 'string' && !isNumber(l))) return fail('le etichette sono testi o numeri');
  const parsed: { name: string; values: number[] }[] = [];
  for (const [i, s] of rawSeries.entries()) {
    if (s.values.length !== labels.length) return fail(`serie "${names[i]}": ${s.values.length} valori per ${labels.length} etichette`);
    if (!s.values.every(isNumber)) return fail(`serie "${names[i]}": i valori devono essere numeri finiti`);
    parsed.push({ name: names[i], values: s.values as number[] });
  }

  if (type === 'pie') {
    if (parsed[0].values.some((v) => v < 0)) return fail('la torta non ammette valori negativi');
    if (!(parsed[0].values.reduce((a, b) => a + b, 0) > 0)) return fail('la somma dei valori della torta deve essere maggiore di zero');
    if (labels.length > MAX_SLICES) {
      notes.push(`Mostrate le prime ${MAX_SLICES} voci su ${labels.length}.`);
      labels = labels.slice(0, MAX_SLICES);
      parsed[0].values = parsed[0].values.slice(0, MAX_SLICES);
    }
  } else if (labels.length * parsed.length > MAX_POINTS) {
    const each = Math.max(1, Math.floor(MAX_POINTS / parsed.length));
    notes.push(`Troppi punti (${labels.length * parsed.length}): ne mostro al massimo ${each} per serie.`);
    labels = labels.slice(0, each);
    for (const s of parsed) s.values = s.values.slice(0, each);
  }
  spec.labels = labels;
  spec.series = parsed;
  return { ok: true, spec, notes };
}
