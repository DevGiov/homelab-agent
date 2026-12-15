import { describe, expect, it } from 'vitest';
import { MAX_POINTS, MAX_SERIES, MAX_SLICES, parseChartSpec } from './chartSpec';

const parse = (spec: unknown) => parseChartSpec(typeof spec === 'string' ? spec : JSON.stringify(spec));
const error = (spec: unknown) => {
  const r = parse(spec);
  if (r.ok) throw new Error('la specifica doveva essere rifiutata');
  return r.error;
};

const line = { type: 'line', title: 'Spesa', labels: ['Gen', 'Feb'], series: [{ name: 'A', values: [1, 2] }] };

describe('parseChartSpec: specifica valida', () => {
  it('accetta una linea e pulisce i testi', () => {
    const r = parse({ ...line, title: '  Spesa   mensile ', x_label: 'Mese', y_label: 'Euro', unit: '€' });
    expect(r).toMatchObject({ ok: true, notes: [] });
    if (!r.ok) return;
    expect(r.spec).toMatchObject({ type: 'line', title: 'Spesa mensile', xLabel: 'Mese', yLabel: 'Euro', unit: '€', labels: ['Gen', 'Feb'] });
    expect(r.spec.series).toEqual([{ name: 'A', values: [1, 2] }]);
  });

  it('dà un nome alle serie senza nome e accetta etichette numeriche', () => {
    const r = parse({ type: 'bar', labels: [2024, 2025], series: [{ values: [1, 2] }] });
    expect(r.ok && r.spec.series[0].name).toBe('Serie 1');
    expect(r.ok && r.spec.labels).toEqual(['2024', '2025']);
  });

  it('accetta lo scatter con coppie [x, y]', () => {
    const r = parse({ type: 'scatter', series: [{ name: 'p', values: [[1, 2], [3, -4]] }] });
    expect(r.ok && r.spec.points).toEqual([{ name: 'p', values: [[1, 2], [3, -4]] }]);
  });

  it('accetta tutti i tipi', () => {
    for (const type of ['line', 'bar', 'area', 'pie']) expect(parse({ ...line, type }).ok).toBe(true);
  });
});

describe('parseChartSpec: specifica rifiutata', () => {
  it('JSON non valido, non un oggetto, testo troppo lungo', () => {
    expect(error('{non json')).toBe('JSON non valido');
    expect(error('[1,2]')).toContain('oggetto');
    expect(error('null')).toContain('oggetto');
    expect(error(' '.repeat(400_001))).toContain('troppo lunga');
  });

  it('tipo mancante o sconosciuto', () => {
    expect(error({ ...line, type: 'radar' })).toContain('tipo non valido');
    expect(error({ labels: ['a'], series: [{ values: [1] }] })).toContain('tipo non valido');
  });

  it('serie mancanti o malformate', () => {
    expect(error({ type: 'line', labels: ['a'] })).toContain('almeno una serie');
    expect(error({ type: 'line', labels: ['a'], series: [] })).toContain('almeno una serie');
    expect(error({ type: 'line', labels: ['a'], series: [{ name: 'x' }] })).toContain('"values"');
  });

  it('etichette mancanti o di tipo sbagliato', () => {
    expect(error({ type: 'line', series: [{ values: [1] }] })).toContain('etichette');
    expect(error({ type: 'line', labels: [{ a: 1 }], series: [{ values: [1] }] })).toContain('etichette');
  });

  it('valori e etichette di lunghezza diversa', () => {
    expect(error({ ...line, series: [{ name: 'A', values: [1] }] })).toContain('1 valori per 2 etichette');
  });

  it('valori non finiti o non numerici', () => {
    expect(error({ ...line, series: [{ values: [1, '2'] }] })).toContain('numeri finiti');
    expect(error({ ...line, series: [{ values: [1, null] }] })).toContain('numeri finiti');
    // JSON non ha NaN né Infinity, ma 1e999 diventa Infinity al parsing
    expect(error('{"type":"line","labels":["a","b"],"series":[{"values":[1,1e999]}]}')).toContain('numeri finiti');
    expect(error({ type: 'scatter', series: [{ values: [[1, '2']] }] })).toContain('coppia');
    expect(error('{"type":"scatter","series":[{"values":[[1,1e999]]}]}')).toContain('coppia');
    expect(error({ type: 'scatter', series: [{ values: [[1, 2, 3]] }] })).toContain('coppia');
    expect(error({ type: 'scatter', series: [{ values: [] }] })).toContain('senza punti');
  });

  it('torta: niente valori negativi né somma nulla', () => {
    expect(error({ type: 'pie', labels: ['a', 'b'], series: [{ values: [3, -1] }] })).toContain('negativi');
    expect(error({ type: 'pie', labels: ['a', 'b'], series: [{ values: [0, 0] }] })).toContain('maggiore di zero');
  });
});

describe('parseChartSpec: limiti', () => {
  it('taglia le serie oltre il massimo e lo dice', () => {
    const series = Array.from({ length: MAX_SERIES + 3 }, (_, i) => ({ name: `s${i}`, values: [i] }));
    const r = parse({ type: 'bar', labels: ['a'], series });
    expect(r.ok && r.spec.series).toHaveLength(MAX_SERIES);
    expect(r.ok && r.notes.join(' ')).toContain(`prime ${MAX_SERIES} serie su ${MAX_SERIES + 3}`);
  });

  it('taglia i punti oltre il massimo (divisi fra le serie) e lo dice', () => {
    const labels = Array.from({ length: MAX_POINTS }, (_, i) => String(i));
    const values = labels.map((_, i) => i);
    const r = parse({ type: 'line', labels, series: [{ values }, { values }] });
    expect(r.ok).toBe(true);
    if (!r.ok) return;
    expect(r.spec.labels).toHaveLength(MAX_POINTS / 2);
    expect(r.spec.series.every((s) => s.values.length === MAX_POINTS / 2)).toBe(true);
    expect(r.notes.join(' ')).toContain('Troppi punti');
  });

  it('taglia i punti dello scatter', () => {
    const values = Array.from({ length: MAX_POINTS + 10 }, (_, i) => [i, i]);
    const r = parse({ type: 'scatter', series: [{ values }] });
    expect(r.ok && r.spec.points[0].values).toHaveLength(MAX_POINTS);
    expect(r.ok && r.notes).toHaveLength(1);
  });

  it('torta: una sola serie e un massimo di fette', () => {
    const labels = Array.from({ length: MAX_SLICES + 5 }, (_, i) => `v${i}`);
    const values = labels.map(() => 1);
    const r = parse({ type: 'pie', labels, series: [{ values }, { values }] });
    expect(r.ok && r.spec.series).toHaveLength(1);
    expect(r.ok && r.spec.labels).toHaveLength(MAX_SLICES);
    expect(r.ok && r.notes).toHaveLength(2);
  });

  it('accorcia i testi lunghi', () => {
    const r = parse({ ...line, title: 'x'.repeat(500) });
    expect(r.ok && r.spec.title.length).toBeLessThanOrEqual(120);
  });
});

describe('parseChartSpec: il testo resta testo', () => {
  it('non interpreta HTML né funzioni: restano stringhe', () => {
    const r = parse({ ...line, title: '<img src=x onerror=alert(1)>', series: [{ name: '<script>', values: [1, 2] }] });
    expect(r.ok && r.spec.title).toBe('<img src=x onerror=alert(1)>');
    expect(r.ok && r.spec.series[0].name).toBe('<script>');
    // Una "funzione" in un valore non è un numero: rifiutata
    expect(error({ ...line, series: [{ values: ['() => 1', 2] }] })).toContain('numeri finiti');
  });
});
