// Calcoli puri dei grafici nella risposta: tick, formato dei valori, colori delle serie.

/** Tick a passo regolare che coprono [min, max] (1, 2, 2,5 o 5 per una potenza di dieci). `includeZero`: lo zero sta sempre nell'intervallo. */
export function niceTicks(min: number, max: number, includeZero: boolean, count = 4): number[] {
  if (includeZero) {
    min = Math.min(min, 0);
    max = Math.max(max, 0);
  }
  if (!(max > min)) {
    // Intervallo vuoto (un solo valore): si allarga di poco, attorno al valore
    const pad = Math.abs(max) > 0 ? Math.abs(max) * 0.5 : 1;
    min = includeZero ? Math.min(min, 0) : min - pad;
    max = max + pad;
  }
  const rough = (max - min) / count;
  const magnitude = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * magnitude).find((s) => s >= rough) ?? 10 * magnitude;
  const first = Math.floor(min / step + 1e-9);
  const last = Math.ceil(max / step - 1e-9);
  return Array.from({ length: last - first + 1 }, (_, i) => Number(((first + i) * step).toPrecision(12)));
}

const NUMBER = new Intl.NumberFormat('it-IT', { maximumFractionDigits: 2 });
const COMPACT = new Intl.NumberFormat('it-IT', { notation: 'compact', maximumFractionDigits: 1 });

/** Il valore per i tooltip e la tabella, con l'unità: `12,5 €`, `40%`. */
export function formatValue(value: number, unit: string): string {
  const n = NUMBER.format(value);
  if (!unit) return n;
  return unit === '%' ? `${n}%` : `${n} ${unit}`;
}

/** Il valore sull'asse: compatto da mille in su, senza unità (sta nell'etichetta dell'asse). */
export function formatTickValue(value: number): string {
  return Math.abs(value) >= 10_000 ? COMPACT.format(value) : NUMBER.format(value);
}

/** Colore della serie: le variabili `--chart-cat-N` di index.css (chiare e scure secondo il tema). */
export const SERIES_COLOR_COUNT = 12;
export const seriesColor = (index: number): string => `var(--chart-cat-${(index % SERIES_COLOR_COUNT) + 1})`;

/** Indice del valore più vicino a `x` fra `count` posizioni equidistanti da `left` a `left + width` (agli estremi, ai bordi). */
export function nearestIndex(x: number, left: number, width: number, count: number): number {
  if (count <= 1 || width <= 0) return 0;
  return Math.min(count - 1, Math.max(0, Math.round(((x - left) / width) * (count - 1))));
}

/** Percorso di una fetta di torta (angoli in radianti da ore 12, in senso orario). */
export function slicePath(cx: number, cy: number, r: number, from: number, to: number): string {
  const point = (a: number) => `${cx + r * Math.sin(a)},${cy - r * Math.cos(a)}`;
  const large = to - from > Math.PI ? 1 : 0;
  return `M${cx},${cy}L${point(from)}A${r},${r} 0 ${large} 1 ${point(to)}Z`;
}
