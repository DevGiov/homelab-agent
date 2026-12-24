import React from 'react';
import type { PerceptionStatus } from '../../../api/perception';
import { relativeTime } from '../../../utils/relativeTime';

// Chiavi del backend; quelle che non sono qui si ignorano, quelle che mancano valgono 0
const ROWS: Array<[string, string[]]> = [
  ['Ricevute', ['received']],
  ['Scartate', ['rules_discarded', 'gate_discarded']],
  ['Tenute', ['passed']],
  ['Proposte', ['proposals_created']],
];

// Ciò che arriva con un'ora fuori dalla finestra accettata non entra: la riga compare solo se il server la conta
const LATE: [string, string[]] = ['Con un’ora sbagliata', ['out_of_time']];

// Chiave del backend, poi il testo per uno e per più (o zero)
const WAITING: Array<[string, string, string]> = [
  ['observations', 'da controllare', 'da controllare'],
  ['episodes_open', 'discorso ancora aperto', 'discorsi ancora aperti'],
  ['episodes_closed', 'discorso da leggere', 'discorsi da leggere'],
  ['proposals', 'proposta da decidere', 'proposte da decidere'],
];

const STAGES: Record<string, string> = { gate: 'mentre filtrava', extract: 'mentre preparava le proposte' };

export const StatusSummary: React.FC<{ status: PerceptionStatus }> = ({ status }) => {
  const sum = (counts: Record<string, number>, keys: string[]) => keys.reduce((total, key) => total + (counts[key] ?? 0), 0);
  const error = status.last_error;
  const rows = LATE[1][0] in status.counts || LATE[1][0] in status.today ? [...ROWS, LATE] : ROWS;
  return (
    <div className="stack-y-2 text-xs">
      <table className="w-full tabular-nums">
        <thead>
          <tr className="text-fg-muted">
            <th scope="col" className="text-left font-normal py-1"><span className="sr-only">Cosa</span></th>
            <th scope="col" className="text-right font-semibold py-1">Oggi</th>
            <th scope="col" className="text-right font-semibold py-1">In tutto</th>
          </tr>
        </thead>
        <tbody>
          {rows.map(([label, keys]) => (
            <tr key={label} className="border-t border-border">
              <th scope="row" className="text-left font-normal text-fg py-1">{label}</th>
              <td className="text-right text-fg py-1">{sum(status.today, keys)}</td>
              <td className="text-right text-fg-muted py-1">{sum(status.counts, keys)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="text-fg-muted">
        In attesa: {WAITING.map(([key, one, many]) => `${status.waiting[key] ?? 0} ${status.waiting[key] === 1 ? one : many}`).join(', ')}.
      </p>
      {error && (
        <p className="text-amber-300 [overflow-wrap:anywhere]">
          Ultimo problema {relativeTime(error.at) ?? ''}, {STAGES[error.stage] ?? 'durante l’ascolto'} ({error.error}).
        </p>
      )}
    </div>
  );
};
