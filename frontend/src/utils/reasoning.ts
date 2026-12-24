import type { ReasoningEffort } from '../api/chat';

/** Il ragionamento usato dal turno (`metrics.reasoning`): vedi `app/agent/reasoning_record.py`. */
export type ReasoningLevel = 'off' | 'min' | 'low' | 'medium' | 'high' | 'max' | 'default';
type PhaseName = 'select' | 'answer' | 'plan';

export interface ReasoningPhase {
  phase: PhaseName;
  level: ReasoningLevel;
  /** Il controllo inviato al server. */
  sent?: string | null;
  tokens?: number | null;
  /** Il livello della prima chiamata della fase, se poi è cambiato. */
  first?: ReasoningLevel;
}

export interface ReasoningUsed {
  choice: ReasoningEffort;
  difficulty: 'easy' | 'normal' | 'hard' | null;
  phases: ReasoningPhase[];
}

const WORDS: Record<ReasoningLevel, string> = {
  off: 'spento',
  min: 'minimo',
  low: 'basso',
  medium: 'medio',
  high: 'alto',
  max: 'massimo',
  default: 'predefinito',
};
const RANK: ReasoningLevel[] = ['off', 'min', 'low', 'medium', 'high', 'max'];
const PHASES: [PhaseName, string][] = [['select', 'Scelta dei tool'], ['plan', 'Piano'], ['answer', 'Risposta']];
const DIFFICULTY = { easy: 'facile', normal: 'normale', hard: 'difficile' };
const CHOICE: Record<ReasoningEffort, string> = { auto: 'Auto', off: 'Spento', low: 'Basso', high: 'Alto', max: 'Massimo' };

/** La forma del chip su un telefono, dove la riga è già piena: il resto sta nei dettagli. */
export const shortReasoningLabel = (label: string): string => label.replace(/^Ragionamento /, '').replace(' → ', '→').split(':')[0];

/** Il testo del chip sotto la risposta; null se il modello non ha ragionato. */
export function reasoningLabel(used: ReasoningUsed | undefined): string | null {
  const on = used?.phases.filter((p) => p.level !== 'off') ?? [];
  if (!used || !on.length) return null;
  if (used.choice === 'off') {
    if (on.some((p) => p.level === 'min')) return 'minimo: questo modello ragiona sempre';
    if (on.some((p) => p.level === 'default')) return 'predefinito: qui non si spegne';
  }
  const by = (name: PhaseName) => on.find((p) => p.phase === name);
  const select = by('select');
  const shown = by('answer') ?? by('plan') ?? on[0];
  // `default` non sta sulla scala: niente freccia
  if (select && shown.level !== 'default' && select.level !== 'default' && RANK.indexOf(shown.level) > RANK.indexOf(select.level)) {
    return `${WORDS[select.level]} → ${WORDS[shown.level]}`;
  }
  return `Ragionamento ${WORDS[shown.level]}`;
}

/** Le righe dei dettagli: le fasi fatte, la difficoltà e la scelta dell'utente. */
export function reasoningRows(used: ReasoningUsed): [string, string][] {
  const rows: [string, string][] = [];
  for (const [name, title] of PHASES) {
    const p = used.phases.find((x) => x.phase === name);
    if (!p) continue;
    let value = WORDS[p.level];
    if (p.first) value += ` (all'inizio ${WORDS[p.first]})`;
    if (p.tokens) value += ` · ${p.tokens.toLocaleString('it-IT')} token di ragionamento`;
    rows.push([title, value]);
  }
  // La frase intera di ciò che il chip di un telefono abbrevia
  const note = reasoningLabel(used)?.split(': ')[1];
  if (note) rows.push(['Nota', note]);
  if (used.difficulty) rows.push(['Difficoltà stimata', DIFFICULTY[used.difficulty]]);
  rows.push(['La tua scelta', CHOICE[used.choice]]);
  return rows;
}
