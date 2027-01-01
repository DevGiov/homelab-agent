import type { FallbackCounts } from '../../api/metrics';

const REASON_LABELS: Record<string, string> = {
  label: 'dati non ammessi',
  budget: 'tetto di spesa',
  gpu: 'GPU occupata da un gioco',
};

/** "2 per tetto di spesa, 1 per dati non ammessi": i motivi per cui le chiamate sono andate a un altro modello. */
export function fallbackSummary(fallbacks: FallbackCounts): string {
  return Object.entries(fallbacks)
    .filter(([, n]) => n)
    .map(([reason, n]) => `${n} per ${REASON_LABELS[reason] ?? reason}`)
    .join(', ');
}

/** "12 high, 3 low": le chiamate per controllo di ragionamento inviato, dal più usato; senza dato non compaiono. */
export function effortSummary(efforts: Record<string, number>): string {
  return Object.entries(efforts)
    .filter(([effort, n]) => n && effort !== '-')
    .sort(([, a], [, b]) => b - a)
    .map(([effort, n]) => `${n} ${effort}`)
    .join(', ');
}

const ERROR_LABELS: Record<string, string> = {
  timeout: 'tempo scaduto',
  connection: 'connessione',
  stream: 'risposta interrotta dal server',
  other: 'altro',
};

/** "2 HTTP 502, 1 tempo scaduto": gli errori per tipo, dal più frequente. */
export function errorKindSummary(kinds: Record<string, number>): string {
  return Object.entries(kinds)
    .sort(([, a], [, b]) => b - a)
    .map(([kind, n]) => `${n} ${ERROR_LABELS[kind] ?? kind.replace(/^http_/, 'HTTP ')}`)
    .join(', ');
}
