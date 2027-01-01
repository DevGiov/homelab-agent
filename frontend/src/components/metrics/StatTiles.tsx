import React from 'react';
import type { MetricsSummary } from '../../api/metrics';
import { fallbackSummary } from './fallbacks';
import { formatCompact, formatDuration, formatMoney, formatPct, formatRate } from '../../utils/metricsFormat';

const Tile: React.FC<{ label: string; value: string; detail: string; alert?: boolean }> = ({ label, value, detail, alert }) => (
  <div className="rounded-2xl border border-border bg-panel/60 px-3 py-2.5 min-w-0">
    <div className="text-xs text-fg-muted truncate">{label}</div>
    <div className={`text-xl font-semibold mt-0.5 truncate ${alert ? 'text-rose-400' : 'text-fg'}`}>{value}</div>
    <div className="text-xs text-fg-muted mt-0.5 truncate" title={detail}>
      {detail}
    </div>
  </div>
);

/** Riepilogo della finestra: volume e esito dei turni, durata e attese, velocità del modello, cache del prompt e costo. */
export const StatTiles: React.FC<{ summary: MetricsSummary }> = ({ summary }) => {
  const { turns, llm } = summary;
  const errors = turns.by_status.error ?? 0;
  const stopped = turns.by_status.stopped ?? 0;
  const fallbackCalls = Object.values(llm.fallbacks).reduce((sum, n) => sum + (n ?? 0), 0);
  return (
    <div className="grid grid-cols-2 sm:grid-cols-3 xl:grid-cols-5 gap-2">
      <Tile
        label="Turni"
        value={formatCompact(turns.total)}
        detail={`${turns.by_source.chat ?? 0} chat · ${turns.by_source.automation ?? 0} automazioni`}
      />
      <Tile
        label="Turni in errore"
        value={formatCompact(errors)}
        detail={`${turns.total ? formatPct(Math.round((1000 * errors) / turns.total) / 10) : '—'} · ${stopped} interrotti`}
        alert={errors > 0}
      />
      <Tile label="Durata mediana" value={formatDuration(turns.p50_ms)} detail={`p95 ${formatDuration(turns.p95_ms)}`} />
      <Tile
        label="Attesa della risposta"
        value={formatDuration(turns.first_answer.p50_ms)}
        detail={`p95 ${formatDuration(turns.first_answer.p95_ms)} · turno`}
      />
      <Tile
        label="Attesa della prima parola"
        value={formatDuration(llm.first_token.p50_ms)}
        detail={`p95 ${formatDuration(llm.first_token.p95_ms)} · chiamata`}
      />
      <Tile
        label="Avvii a freddo"
        value={llm.cold_starts.count ? formatCompact(llm.cold_starts.count) : '—'}
        detail={llm.cold_starts.count ? `attesa mediana ${formatDuration(llm.cold_starts.p50_ms)}` : 'nessun caricamento registrato'}
      />
      <Tile label="Generazione" value={formatRate(llm.gen_tok_s)} detail={`prompt ${formatRate(llm.prompt_tok_s)}`} />
      <Tile
        label="Prompt dalla cache"
        value={formatPct(llm.cache_hit_pct)}
        detail={`${formatCompact(llm.cached_tokens)} di ${formatCompact(llm.prompt_tokens)} token`}
      />
      <Tile
        label="Costo"
        value={formatMoney(llm.cost_usd)}
        detail={fallbackCalls ? `${fallbackCalls} ${fallbackCalls === 1 ? 'chiamata' : 'chiamate'} passate a un altro modello: ${fallbackSummary(llm.fallbacks)}` : 'nessun cambio di modello'}
        alert={fallbackCalls > 0}
      />
      <Tile
        label="Chiamate a tool"
        value={formatCompact(turns.tool_calls)}
        detail={`${turns.tool_errors} in errore · ${formatCompact(llm.calls)} chiamate LLM`}
        alert={turns.tool_errors > 0}
      />
    </div>
  );
};
