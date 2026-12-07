import React, { useCallback, useEffect, useState } from 'react';
import { ArrowUpRight, Loader2, RefreshCw } from 'lucide-react';
import { getDataExitSummary, type DataExitSummary } from '../../api/security';
import { formatDateTime } from '../../utils/metricsFormat';
import { describeDestination, isLevel, LABEL_NAMES } from '../../utils/sensitivity';
import { SensitivityChip } from '../sensitivity/SensitivityChip';

const PERIODS = [
  { hours: 24, label: 'Ultime 24 ore' },
  { hours: 168, label: 'Ultimi 7 giorni' },
  { hours: 720, label: 'Ultimi 30 giorni' },
];

/** Etichette abbassate a mano (backend: audit_log.LABEL_TARGETS): non sono uscite, restano fuori dal riepilogo. */
const LOWERED_TARGETS: Record<string, string> = {
  thread: 'conversazione',
  fact: 'fatto',
  kb: 'documento',
};

const FLOW_TEXT: Record<string, string> = {
  ask: 'conferma chiesta',
  deny: 'bloccata',
  lowered: 'livello abbassato',
};

type ExitCountKey = 'allow' | 'clean' | 'memory_not_disclosed' | 'ask' | 'approved' | 'deny';
type Destination = DataExitSummary['destinations'][number];

const EXIT_COLUMNS: Array<{ key: ExitCountKey; label: string; accent?: boolean }> = [
  { key: 'allow', label: 'Consentite' },
  { key: 'clean', label: 'Riscritte' },
  { key: 'memory_not_disclosed', label: 'Verificate' },
  { key: 'ask', label: 'Conferme', accent: true },
  { key: 'approved', label: 'Autorizzate' },
  { key: 'deny', label: 'Bloccate' },
];

/** "Autorizzate" conta anche le uscite coperte da un permesso già dato per la chat. */
const exitCount = (d: Destination, key: ExitCountKey) => (key === 'approved' ? d.approved + (d.permitted ?? 0) : (d[key] ?? 0));

/** Quota delle conferme approvate senza modifiche (backend: audit_log.flow_summary, approved_share). */
const formatShare = (share: number | null | undefined) => (share == null ? '—' : `${Math.round(share * 100)}%`);

const SHARE_TITLE =
  'Conferme approvate così com\'erano, sul totale delle conferme chieste nel periodo. Vicino al 100% vuol dire che le conferme sono rumore.';

/** Quanto spesso il controllo delle uscite di dati interviene: per destinazione, e le ultime richieste di conferma. */
export const DataExitsSection: React.FC = () => {
  const [hours, setHours] = useState(168);
  const [data, setData] = useState<DataExitSummary | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setData(await getDataExitSummary(hours));
    } catch (err) {
      console.warn('Riepilogo delle uscite di dati non caricato:', err);
      setError('Riepilogo non disponibile.');
    } finally {
      setLoading(false);
    }
  }, [hours]);

  useEffect(() => {
    load();
  }, [load]);

  const destinations = (data?.destinations ?? []).filter((d) => !(d.destination in LOWERED_TARGETS));
  const totals = destinations.reduce(
    (acc, d) => ({
      allow: acc.allow + d.allow,
      clean: acc.clean + (d.clean ?? 0),
      verified: acc.verified + (d.memory_not_disclosed ?? 0),
      ask: acc.ask + d.ask,
      approved: acc.approved + exitCount(d, 'approved'),
      approvedAsked: acc.approvedAsked + Math.min(d.approved, d.ask),
      deny: acc.deny + d.deny,
    }),
    { allow: 0, clean: 0, verified: 0, ask: 0, approved: 0, approvedAsked: 0, deny: 0 }
  );
  const totalShare = totals.ask ? totals.approvedAsked / totals.ask : null;

  return (
    <div className="bg-panel/70 border border-border rounded-xl p-3.5 stack-y-2.5" data-testid="data-exits">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <ArrowUpRight size={15} className="text-amber-400" />
          <h3 className="text-xs font-semibold text-fg">Uscite di dati</h3>
        </div>
        <div className="flex items-center gap-1.5 min-w-0">
          <select
            value={hours}
            onChange={(e) => setHours(Number(e.target.value))}
            className="min-w-0 bg-bg/60 border border-border rounded-md px-1.5 py-0.5 text-xs text-fg cursor-pointer"
            aria-label="Periodo"
          >
            {PERIODS.map((p) => (
              <option key={p.hours} value={p.hours} className="bg-panel text-fg">
                {p.label}
              </option>
            ))}
          </select>
          <button onClick={load} disabled={loading} className="shrink-0 p-1 text-fg-muted hover:text-fg transition rounded-sm cursor-pointer" title="Aggiorna" aria-label="Aggiorna">
            <RefreshCw size={12} className={loading ? 'animate-spin' : ''} />
          </button>
        </div>
      </div>
      <p className="text-xs text-fg-muted leading-relaxed">
        Ogni chiamata che porta dati fuori dal backend passa da un controllo: <strong>consentita</strong> se la destinazione può
        ricevere quei dati. Se non può, l'agente prova a <strong>riscrivere</strong> la chiamata vedendo solo la richiesta e i
        dati che la destinazione può ricevere; se i dati riservati sono solo ricordi, risposte o risultati di cui conosce il
        testo, il modello locale <strong>verifica</strong> se escono davvero; se non basta, <strong>chiede conferma</strong>{' '}
        mostrando cosa invierebbe. Se quasi tutte le conferme vengono approvate senza modifiche, sono rumore.
      </p>

      {error && (
        <p role="alert" className="text-xs text-rose-300">
          {error}
        </p>
      )}
      {loading && !data ? (
        <div className="flex items-center justify-center p-3 text-xs text-fg-muted">
          <Loader2 size={14} className="animate-spin mr-2" /> Caricamento…
        </div>
      ) : destinations.length === 0 ? (
        <p className="text-xs text-fg-muted italic">Nessuna uscita di dati nel periodo.</p>
      ) : (
        <>
          <div className="text-xs text-fg">
            {totals.allow} consentite · {totals.clean} riscritte senza dati riservati · {totals.verified} verificate dal modello locale ·{' '}
            <span className="text-amber-300">{totals.ask} conferme chieste</span> · {totals.approved} autorizzate ·{' '}
            {totals.deny} bloccate ·{' '}
            <span title={SHARE_TITLE}>conferme approvate senza modifiche: {formatShare(totalShare)}</span>
          </div>
          {/* Sotto sm ogni destinazione è una scheda impilata (la tabella a sei colonne scorrerebbe in orizzontale); da sm la tabella */}
          <ul aria-label="Uscite per destinazione" className="stack-y-1.5 sm:hidden">
            {destinations.map((d) => (
              <li key={d.destination} className="rounded-lg border border-border/60 bg-bg/40 px-2.5 py-1.5" title={d.destination}>
                <div className="text-xs font-medium text-fg break-words">{describeDestination(d.destination)}</div>
                <dl className="mt-1 grid grid-cols-2 gap-x-3 gap-y-0.5 text-xs">
                  {EXIT_COLUMNS.map(({ key, label, accent }) => (
                    <div key={key} className="flex items-baseline justify-between gap-2">
                      <dt className="text-fg-muted">{label}</dt>
                      <dd className={`tabular-nums ${accent ? 'text-amber-300' : 'text-fg'}`}>{exitCount(d, key)}</dd>
                    </div>
                  ))}
                  <div className="flex items-baseline justify-between gap-2" title={SHARE_TITLE}>
                    <dt className="text-fg-muted">Senza modifiche</dt>
                    <dd className="tabular-nums text-fg">{formatShare(d.approved_share)}</dd>
                  </div>
                </dl>
              </li>
            ))}
          </ul>
          <div className="hidden sm:block overflow-x-auto">
            <table className="w-full text-xs">
              <thead>
                <tr className="text-fg-muted text-left">
                  <th className="font-medium py-1 pr-2">Destinazione</th>
                  {EXIT_COLUMNS.map(({ key, label }) => (
                    <th key={key} className="font-medium py-1 px-2 text-right">
                      {label}
                    </th>
                  ))}
                  <th className="font-medium py-1 pl-2 text-right" title={SHARE_TITLE}>
                    Senza modifiche
                  </th>
                </tr>
              </thead>
              <tbody>
                {destinations.map((d) => (
                  <tr key={d.destination} className="border-t border-border/50">
                    <td className="py-1 pr-2 text-fg" title={d.destination}>
                      {describeDestination(d.destination)}
                    </td>
                    {EXIT_COLUMNS.map(({ key, accent }) => (
                      <td key={key} className={`py-1 px-2 text-right tabular-nums ${accent ? 'text-amber-300' : ''}`}>
                        {exitCount(d, key)}
                      </td>
                    ))}
                    <td className="py-1 pl-2 text-right tabular-nums">{formatShare(d.approved_share)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}

      {(data?.recent.length ?? 0) > 0 && (
        <div className="stack-y-1 pt-1 border-t border-border/60">
          <div className="text-xs font-semibold text-fg-muted uppercase tracking-wider">Ultime richieste</div>
          {data!.recent.map((e, i) => (
            <div key={`${e.timestamp}-${i}`} className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs">
              <span className="text-fg-muted tabular-nums">{formatDateTime(e.timestamp)}</span>
              <span className="text-fg">{FLOW_TEXT[e.flow] ?? e.flow}</span>
              {e.flow === 'lowered' ? (
                <span className="text-fg-muted">{LOWERED_TARGETS[e.destination] ?? e.destination}</span>
              ) : (
                <span className="text-fg-muted">{describeDestination(e.destination)}</span>
              )}
              {isLevel(e.label) && (e.flow === 'lowered' ? <span>a {LABEL_NAMES[e.label].toLowerCase()}</span> : <SensitivityChip tag={{ label: e.label }} always />)}
              {e.summary && <span className="font-mono text-fg-muted truncate max-w-full sm:max-w-[20rem]" title={e.summary}>{e.summary}</span>}
            </div>
          ))}
        </div>
      )}
    </div>
  );
};
