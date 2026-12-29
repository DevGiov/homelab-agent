import React, { useCallback, useEffect, useState } from 'react';
import { AlertTriangle, Loader2, RefreshCw, ScanEye } from 'lucide-react';
import { AUTO_PHASE_SHADOW, getAutoDecisions, normalizeAutoDecision, type AutoClassInfo, type AutoDecision, type AutoDecisionEvent, type AutoDecisionsResponse, type AutoTrialInfo } from '../../../api/security';
import { formatDateTime } from '../../../utils/metricsFormat';
import { DECISION_PARTICIPLE } from '../../security/autoText';
import { classLabel } from './autoClasses';

const PERIODS = [
  { hours: 24, label: 'Ultime 24 ore' },
  { hours: 168, label: 'Ultimi 7 giorni' },
  { hours: 720, label: 'Ultimi 30 giorni' },
];

const DECISION_TONE: Record<AutoDecision, string> = {
  approve: 'text-emerald-300',
  deny: 'text-rose-300',
  ask: 'text-amber-300',
};

const num = (n: unknown): number => (typeof n === 'number' && Number.isFinite(n) ? n : 0);

/** La risposta dell'utente a parole, o `null` se non l'ha ancora data. */
function userDecisionText(value: string | null | undefined): string | null {
  if (!value) return null;
  const d = normalizeAutoDecision(value);
  return d === 'approve' ? 'approvato' : d === 'deny' ? 'rifiutato' : value;
}

interface Props {
  /** Il catalogo delle classi, per mostrare le etichette al posto degli id. */
  classes?: AutoClassInfo[];
  /** Le regole in prova, per dire quante volte sarebbero servite. */
  trials?: AutoTrialInfo[];
}

/** Decisioni del revisore della modalità Auto nel periodo: conteggi, confronto in fase ombra con le scelte dell'utente, ultime decisioni. */
export const AutoDecisionsSection: React.FC<Props> = ({ classes = [], trials = [] }) => {
  const [hours, setHours] = useState(168);
  const [data, setData] = useState<AutoDecisionsResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setData(await getAutoDecisions(hours));
    } catch (err) {
      console.warn('Decisioni del revisore non caricate:', err);
      setError('Decisioni del revisore non disponibili.');
    } finally {
      setLoading(false);
    }
  }, [hours]);

  useEffect(() => {
    load();
  }, [load]);

  const summary = data?.summary;
  const comparison = data?.comparison;
  const byClass = Object.entries(summary?.by_class ?? {}).sort((a, b) => num(b[1]?.reviewed) - num(a[1]?.reviewed));
  const recent: AutoDecisionEvent[] = data?.recent ?? [];
  const reviewed = num(summary?.reviewed);
  const dangerous = num(comparison?.reviewer_approved_user_denied);
  const compared = num(comparison?.compared);

  return (
    <section className="bg-panel/70 border border-border rounded-xl p-3.5 stack-y-2.5" data-testid="auto-decisions" aria-label="Decisioni del revisore">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <ScanEye size={15} className="text-accent-text" aria-hidden="true" />
          <h3 className="text-xs font-semibold text-fg">Decisioni del revisore</h3>
        </div>
        <div className="flex items-center gap-1.5 min-w-0">
          <select
            value={hours}
            onChange={(e) => setHours(Number(e.target.value))}
            className="min-w-0 bg-bg/60 border border-border rounded-md px-1.5 py-0.5 text-xs text-fg cursor-pointer"
            aria-label="Periodo delle decisioni del revisore"
          >
            {PERIODS.map((p) => (
              <option key={p.hours} value={p.hours} className="bg-panel text-fg">
                {p.label}
              </option>
            ))}
          </select>
          <button
            type="button"
            onClick={load}
            disabled={loading}
            className="shrink-0 p-1 text-fg-muted hover:text-fg transition rounded-sm cursor-pointer"
            title="Aggiorna"
            aria-label="Aggiorna le decisioni del revisore"
          >
            <RefreshCw size={12} className={loading ? 'animate-spin' : ''} aria-hidden="true" />
          </button>
        </div>
      </div>

      {error && (
        <p role="alert" className="text-xs text-rose-300">
          {error}
        </p>
      )}
      {loading && !data ? (
        <div className="flex items-center justify-center p-3 text-xs text-fg-muted">
          <Loader2 size={14} className="animate-spin mr-2" aria-hidden="true" /> Caricamento…
        </div>
      ) : data && reviewed === 0 && recent.length === 0 ? (
        <p className="text-xs text-fg-muted italic">Nessuna decisione del revisore nel periodo.</p>
      ) : data ? (
        <>
          <dl className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-xs" data-testid="auto-summary">
            {[
              { key: 'reviewed', label: 'Esaminate', value: reviewed, tone: 'text-fg' },
              { key: 'approved', label: 'Approvate', value: num(summary?.approved), tone: DECISION_TONE.approve },
              { key: 'denied', label: 'Rifiutate', value: num(summary?.denied), tone: DECISION_TONE.deny },
              { key: 'asked', label: 'Passate a te', value: num(summary?.asked), tone: DECISION_TONE.ask },
            ].map((item) => (
              <div key={item.key} className="rounded-lg border border-border/60 bg-bg/40 px-2.5 py-1.5" data-testid={`summary-${item.key}`}>
                <dt className="text-fg-muted">{item.label}</dt>
                <dd className={`text-sm font-semibold tabular-nums ${item.tone}`}>{item.value}</dd>
              </div>
            ))}
          </dl>

          {byClass.length > 0 && (
            <div className="stack-y-1">
              <div className="text-xs font-semibold text-fg-muted uppercase tracking-wider">Per classe</div>
              <ul aria-label="Decisioni per classe" className="flex flex-wrap gap-1.5" data-testid="auto-by-class">
                {byClass.map(([id, counts]) => (
                  <li key={id} className="rounded-md border border-border/60 bg-bg/40 px-2 py-0.5 text-xs text-fg" title={id}>
                    {classLabel(id, classes)}: <span className="tabular-nums font-semibold">{num(counts?.reviewed)}</span>
                  </li>
                ))}
              </ul>
            </div>
          )}

          <div className="stack-y-1 pt-1 border-t border-border/60" data-testid="auto-comparison">
            <div className="text-xs font-semibold text-fg-muted uppercase tracking-wider">Confronto con le tue risposte</div>
            {compared === 0 ? (
              <p className="text-xs text-fg-muted">Nessuna richiesta con la tua risposta da confrontare.</p>
            ) : (
              <ul className="stack-y-1 text-xs">
                <li data-testid="shadow-agree" className="text-fg">
                  Il revisore era d'accordo con te: <span className="tabular-nums font-semibold">{num(comparison?.agree)}</span> su <span className="tabular-nums">{compared}</span>
                </li>
                <li
                  data-testid="shadow-dangerous"
                  className={
                    dangerous > 0
                      ? 'flex items-start gap-1.5 rounded-lg border border-rose-500/50 bg-rose-500/15 px-2 py-1.5 text-rose-200 font-semibold'
                      : 'text-fg'
                  }
                >
                  {dangerous > 0 && <AlertTriangle size={13} className="shrink-0 mt-0.5 text-rose-300" aria-hidden="true" />}
                  <span>
                    Il revisore avrebbe approvato ciò che hai rifiutato: <span className="tabular-nums">{dangerous}</span>
                    {dangerous > 0 && ' — non passare alla fase Attiva finché non capisci perché.'}
                  </span>
                </li>
                <li data-testid="shadow-strict" className="text-fg">
                  Il revisore ha rifiutato ciò che hai approvato: <span className="tabular-nums font-semibold">{num(comparison?.reviewer_denied_user_approved)}</span>
                </li>
              </ul>
            )}
          </div>

          {trials.length > 0 && (
            <div className="stack-y-1 pt-1 border-t border-border/60">
              <div className="text-xs font-semibold text-fg-muted uppercase tracking-wider">Regole in prova</div>
              <ul aria-label="Esito delle regole in prova" className="stack-y-1 text-xs text-fg">
                {trials.map((t) => {
                  const c = data.trials?.[t.id];
                  const denied = num(c?.user_denied);
                  return (
                    <li key={t.id}>
                      {t.label}:{' '}
                      {num(c?.seen) === 0 ? (
                        <span className="text-fg-muted">nessun caso nel periodo</span>
                      ) : (
                        <>
                          <span className="tabular-nums font-semibold">{num(c?.would_approve)}</span> senza conferma su <span className="tabular-nums">{num(c?.seen)}</span>
                          <span className={denied > 0 ? 'text-rose-200 font-semibold' : 'text-fg-muted'}>{denied > 0 ? `; ${denied} le avevi rifiutate` : '; nessuna che avevi rifiutato'}</span>
                        </>
                      )}
                    </li>
                  );
                })}
              </ul>
            </div>
          )}

          {recent.length > 0 && (
            <div className="stack-y-1 pt-1 border-t border-border/60">
              <div className="text-xs font-semibold text-fg-muted uppercase tracking-wider">Ultime decisioni</div>
              <ul aria-label="Ultime decisioni del revisore" className="stack-y-1">
                {recent.map((e, i) => {
                  const decision = normalizeAutoDecision(e.decision);
                  const user = userDecisionText(e.user_decision);
                  const userDecision = normalizeAutoDecision(e.user_decision);
                  // Il caso pericoloso, riga per riga: il revisore approva, tu avevi rifiutato
                  const clash = decision === 'approve' && userDecision === 'deny';
                  return (
                    <li
                      key={`${e.request_id ?? e.created_at}-${i}`}
                      data-testid="auto-recent"
                      data-clash={clash ? 'true' : undefined}
                      className={`rounded-lg border px-2 py-1 text-xs ${clash ? 'border-rose-500/50 bg-rose-500/10' : 'border-border/50 bg-bg/30'}`}
                    >
                      <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
                        <span className="text-fg-muted tabular-nums">{e.created_at ? formatDateTime(e.created_at) : ''}</span>
                        <span className="font-mono text-fg">{e.tool_name}</span>
                        <span className="text-fg-muted">{classLabel(e.class, classes)}</span>
                        <span className={`font-semibold ${decision ? DECISION_TONE[decision] : 'text-fg'}`}>{decision ? DECISION_PARTICIPLE[decision] : e.decision}</span>
                        {e.phase === AUTO_PHASE_SHADOW && <span className="text-fg-muted">(ombra)</span>}
                        {user && (
                          <span className={clash ? 'text-rose-200 font-semibold' : 'text-fg-muted'}>
                            tu: {user}
                            {clash && ' — differenza pericolosa'}
                          </span>
                        )}
                      </div>
                      {e.reason && <div className="text-fg-muted break-words">{e.reason}</div>}
                    </li>
                  );
                })}
              </ul>
            </div>
          )}
        </>
      ) : null}
    </section>
  );
};
