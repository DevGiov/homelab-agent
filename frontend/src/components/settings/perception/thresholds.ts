import type { Threshold } from '../../../api/perception';

export const THRESHOLD_FIELDS = [
  ['min', 'Sotto'],
  ['max', 'Sopra'],
  ['change', 'Cambio di almeno'],
] as const;

export type ThresholdDraft = Record<(typeof THRESHOLD_FIELDS)[number][0], string>;

export const EMPTY_THRESHOLD: ThresholdDraft = { min: '', max: '', change: '' };

const text = (value: number | null) => (value === null || value === undefined ? '' : String(value).replace('.', ','));

export const draftOfThresholds = (thresholds: Record<string, Threshold>): Record<string, ThresholdDraft> =>
  Object.fromEntries(Object.entries(thresholds).map(([name, t]) => [name, { min: text(t.min), max: text(t.max), change: text(t.change) }]));

/** Le soglie scritte, come le vuole il server; o il messaggio su ciò che non va. Si accetta la virgola. */
export function parseThresholds(draft: Record<string, ThresholdDraft>): Record<string, Threshold> | string {
  const out: Record<string, Threshold> = {};
  for (const [name, fields] of Object.entries(draft)) {
    const threshold: Threshold = { min: null, max: null, change: null };
    for (const [field, label] of THRESHOLD_FIELDS) {
      const written = fields[field].trim();
      if (!written) continue;
      const value = Number(written.replace(',', '.'));
      if (!Number.isFinite(value)) return `«${name}», ${label.toLocaleLowerCase('it')}: «${written}» non è un numero.`;
      if (field === 'change' && value <= 0) return `«${name}»: il cambio deve essere più di zero.`;
      threshold[field] = value;
    }
    out[name] = threshold;
  }
  return out;
}
