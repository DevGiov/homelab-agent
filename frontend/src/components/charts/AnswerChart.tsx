import React, { useMemo, useState } from 'react';
import { useWidth } from './useWidth';
import type { ChartSpec } from '../../utils/chartSpec';
import { formatTickValue, formatValue, nearestIndex, niceTicks, seriesColor, slicePath } from '../../utils/chartGeometry';

const TYPE_NAME: Record<ChartSpec['type'], string> = {
  line: 'a linee',
  bar: 'a barre',
  area: 'ad area',
  pie: 'a torta',
  scatter: 'a dispersione',
};
const TABLE_ROWS = 500;
const MARK = 6;

interface Hover {
  i: number;
  /** Indice della serie (scatter). */
  s?: number;
}

const short = (label: string, max = 12) => (label.length > max ? `${label.slice(0, max - 1)}…` : label);

function seriesOf(spec: ChartSpec): { name: string; count: number }[] {
  return spec.type === 'scatter'
    ? spec.points.map((s) => ({ name: s.name, count: s.values.length }))
    : spec.series.map((s) => ({ name: s.name, count: s.values.length }));
}

function ariaLabel(spec: ChartSpec): string {
  const series = seriesOf(spec);
  const total = series.reduce((sum, s) => sum + s.count, 0);
  const what = spec.type === 'pie' ? `${total} voci` : `${series.length} serie, ${total} punti`;
  return `${spec.title || 'Grafico'}: grafico ${TYPE_NAME[spec.type]}, ${what}. I valori sono nella tabella "Dati".`;
}

/** Grafico della risposta, in SVG nei colori del tema: tooltip al passaggio o al tocco, legenda, tabella dei dati. */
export const AnswerChart: React.FC<{ spec: ChartSpec; notes?: string[] }> = ({ spec, notes = [] }) => {
  const [showData, setShowData] = useState(false);
  const label = ariaLabel(spec);
  const names = seriesOf(spec).map((s) => s.name);
  const pieTotal = spec.type === 'pie' ? spec.series[0].values.reduce((a, b) => a + b, 0) : 0;
  const legend =
    spec.type === 'pie'
      ? spec.labels.map((l, i) => ({ name: l, color: seriesColor(i) }))
      : names.length > 1
        ? names.map((n, i) => ({ name: n, color: seriesColor(i) }))
        : [];

  return (
    <figure className="my-3 rounded-2xl border border-border bg-panel/60 p-3 min-w-0 font-sans" data-chart-type={spec.type}>
      <figcaption className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 mb-2">
        <span className="text-xs font-semibold text-fg">{spec.title || 'Grafico'}</span>
        <button
          type="button"
          aria-pressed={showData}
          onClick={() => setShowData((v) => !v)}
          className={`text-xs px-2 py-0.5 rounded-sm border transition ${
            showData ? 'border-accent text-accent-text bg-accent-subtle' : 'border-border/60 text-fg-muted hover:text-fg bg-panel/60 hover:bg-panel'
          }`}
        >
          Dati
        </button>
      </figcaption>

      {legend.length > 0 && (
        <ul className="flex flex-wrap gap-x-3 gap-y-1 mb-2 text-xs text-fg-muted list-none p-0" aria-label="Legenda">
          {legend.map((l, i) => (
            <li key={`${l.name}-${i}`} className="flex items-center gap-1.5">
              <span className="w-2.5 h-2.5 rounded-xs shrink-0" style={{ backgroundColor: l.color }} />
              {l.name}
              {spec.type === 'pie' && pieTotal > 0 && (
                <span className="tabular-nums">{formatValue((spec.series[0].values[i] / pieTotal) * 100, '%')}</span>
              )}
            </li>
          ))}
        </ul>
      )}

      {showData ? <DataTable spec={spec} /> : spec.type === 'pie' ? <PieChart spec={spec} label={label} /> : <CartesianChart spec={spec} label={label} />}

      {notes.length > 0 && <p className="mt-2 text-xs text-fg-muted">{notes.join(' ')}</p>}
    </figure>
  );
};

const Tooltip: React.FC<{ left: number; top?: number; title: string; rows: { color: string; name: string; value: string }[] }> = ({ left, top = 0, title, rows }) => (
  <div
    role="status"
    className="absolute -translate-x-1/2 pointer-events-none rounded-lg border border-border bg-panel px-2 py-1.5 text-xs shadow-lg whitespace-nowrap z-10"
    style={{ left, top }}
  >
    {title && <div className="text-fg-muted mb-0.5">{title}</div>}
    {rows.map((r, i) => (
      <div key={`${r.name}-${i}`} className="flex items-center gap-1.5 text-fg">
        <span className="w-2 h-2 rounded-xs shrink-0" style={{ backgroundColor: r.color }} />
        {r.name && <span className="text-fg-muted">{r.name}</span>}
        <span className="font-semibold tabular-nums ml-auto pl-2">{r.value}</span>
      </div>
    ))}
  </div>
);

const CartesianChart: React.FC<{ spec: ChartSpec; label: string }> = ({ spec, label }) => {
  const [ref, width] = useWidth<HTMLDivElement>();
  const [hover, setHover] = useState<Hover | null>(null);
  const { type, unit } = spec;
  const scatter = type === 'scatter';
  const bar = type === 'bar';
  const height = width < 420 ? 210 : 250;

  const geo = useMemo(() => {
    const ys = scatter ? spec.points.flatMap((s) => s.values.map((p) => p[1])) : spec.series.flatMap((s) => s.values);
    let yLo = Infinity;
    let yHi = -Infinity;
    for (const v of ys) {
      if (v < yLo) yLo = v;
      if (v > yHi) yHi = v;
    }
    const yTicks = niceTicks(yLo, yHi, bar || type === 'area');
    let xTicks: number[] = [];
    if (scatter) {
      let lo = Infinity;
      let hi = -Infinity;
      for (const s of spec.points) for (const p of s.values) { if (p[0] < lo) lo = p[0]; if (p[0] > hi) hi = p[0]; }
      xTicks = niceTicks(lo, hi, false);
    }
    return { yTicks, xTicks };
  }, [spec, scatter, bar, type]);

  const yAxis = [spec.yLabel, unit && `(${unit})`].filter(Boolean).join(' ');
  const tickChars = Math.max(...geo.yTicks.map((t) => formatTickValue(t).length));
  const padLeft = Math.max(34, 12 + tickChars * 7);
  const padTop = 8 + (yAxis ? 16 : 0);
  const padBottom = 22 + (spec.xLabel ? 16 : 0);
  const padRight = 12;
  const plotW = Math.max(40, width - padLeft - padRight);
  const plotH = height - padTop - padBottom;
  const yMin = geo.yTicks[0];
  const yMax = geo.yTicks[geo.yTicks.length - 1];
  const y = (v: number) => padTop + plotH - ((v - yMin) / (yMax - yMin)) * plotH;
  const n = spec.labels.length;
  const band = plotW / Math.max(1, n);
  const xMin = geo.xTicks[0];
  const xMax = geo.xTicks[geo.xTicks.length - 1];
  const inner = 6; // line e area: i punti agli estremi restano dentro il riquadro
  const xAt = (i: number) => (bar ? padLeft + band * (i + 0.5) : n <= 1 ? padLeft + plotW / 2 : padLeft + inner + ((plotW - 2 * inner) * i) / (n - 1));
  const xScatter = (v: number) => padLeft + inner + ((v - xMin) / (xMax - xMin)) * (plotW - 2 * inner);

  const onMove = (e: React.PointerEvent<SVGSVGElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    const px = e.clientX - rect.left;
    const py = e.clientY - rect.top;
    if (scatter) {
      let best: Hover | null = null;
      let bestD = 24 * 24;
      spec.points.forEach((s, si) =>
        s.values.forEach((p, i) => {
          const d = (xScatter(p[0]) - px) ** 2 + (y(p[1]) - py) ** 2;
          if (d < bestD) {
            bestD = d;
            best = { s: si, i };
          }
        }),
      );
      setHover(best);
      return;
    }
    if (px < padLeft || px > padLeft + plotW) return setHover(null);
    setHover({ i: bar ? Math.min(n - 1, Math.floor((px - padLeft) / band)) : nearestIndex(px, padLeft + inner, plotW - 2 * inner, n) });
  };

  const labelEvery = Math.max(1, Math.ceil(n / Math.max(2, Math.floor(plotW / 64))));
  const baseline = y(Math.min(Math.max(0, yMin), yMax));

  let tip: React.ReactNode = null;
  if (hover) {
    if (scatter && hover.s != null) {
      const p = spec.points[hover.s].values[hover.i];
      const left = Math.min(Math.max(xScatter(p[0]), 90), width - 90);
      tip = (
        <Tooltip
          left={left}
          title={spec.points[hover.s].name}
          rows={[
            { color: seriesColor(hover.s), name: spec.xLabel || 'x', value: formatValue(p[0], '') },
            { color: seriesColor(hover.s), name: spec.yLabel || 'y', value: formatValue(p[1], unit) },
          ]}
        />
      );
    } else if (!scatter) {
      tip = (
        <Tooltip
          left={Math.min(Math.max(xAt(hover.i), 90), width - 90)}
          title={spec.labels[hover.i]}
          rows={spec.series.map((s, si) => ({ color: seriesColor(si), name: s.name, value: formatValue(s.values[hover.i], unit) }))}
        />
      );
    }
  }

  return (
    <div ref={ref} className="relative">
      <svg
        width={width}
        height={height}
        role="img"
        aria-label={label}
        className="block"
        style={{ touchAction: 'pan-y' }}
        onPointerMove={onMove}
        onPointerDown={onMove}
        onPointerLeave={(e) => e.pointerType === 'mouse' && setHover(null)}
      >
        {yAxis && (
          <text x={padLeft} y={10} className="fill-fg-muted text-xs">
            {yAxis}
          </text>
        )}
        {geo.yTicks.map((t) => (
          <g key={t}>
            <line x1={padLeft} x2={width - padRight} y1={y(t)} y2={y(t)} stroke="var(--chart-grid)" strokeWidth={1} />
            <text x={padLeft - 6} y={y(t)} dy="0.32em" textAnchor="end" className="fill-fg-muted text-xs tabular-nums">
              {formatTickValue(t)}
            </text>
          </g>
        ))}
        {scatter
          ? geo.xTicks.map((t) => (
              <text key={t} x={xScatter(t)} y={height - padBottom + 14} textAnchor="middle" className="fill-fg-muted text-xs tabular-nums">
                {formatTickValue(t)}
              </text>
            ))
          : spec.labels.map((l, i) =>
              i % labelEvery === 0 ? (
                <text key={i} x={xAt(i)} y={height - padBottom + 14} textAnchor="middle" className="fill-fg-muted text-xs">
                  {short(l)}
                </text>
              ) : null,
            )}
        {spec.xLabel && (
          <text x={padLeft + plotW / 2} y={height - 3} textAnchor="middle" className="fill-fg-muted text-xs">
            {spec.xLabel}
          </text>
        )}

        {hover && !scatter && !bar && <line x1={xAt(hover.i)} x2={xAt(hover.i)} y1={padTop} y2={padTop + plotH} stroke="var(--chart-axis)" strokeWidth={1} />}
        {hover && !scatter && bar && <rect x={padLeft + band * hover.i} y={padTop} width={band} height={plotH} fill="var(--chart-hover)" />}

        {bar &&
          spec.series.map((s, si) => {
            const w = Math.max(1, Math.min(32, (band * 0.8) / spec.series.length));
            const start = (band - w * spec.series.length) / 2;
            return (
              <g key={si} fill={seriesColor(si)}>
                {s.values.map((v, i) => {
                  const top = Math.min(y(v), baseline);
                  return <rect key={i} x={padLeft + band * i + start + w * si} y={top} width={w - (w > 3 ? 1 : 0)} height={Math.abs(y(v) - baseline)} rx={w > 6 ? 2 : 0} />;
                })}
              </g>
            );
          })}

        {(type === 'line' || type === 'area') &&
          spec.series.map((s, si) => {
            const d = s.values.map((v, i) => `${i === 0 ? 'M' : 'L'}${xAt(i).toFixed(1)},${y(v).toFixed(1)}`).join('');
            const color = seriesColor(si);
            return (
              <g key={si}>
                {type === 'area' && n > 1 && (
                  <path d={`${d}L${xAt(n - 1).toFixed(1)},${baseline}L${xAt(0).toFixed(1)},${baseline}Z`} fill={color} fillOpacity={0.18} />
                )}
                <path d={d} fill="none" stroke={color} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
                {s.values.map((v, i) =>
                  n <= 40 || hover?.i === i ? (
                    <circle key={i} cx={xAt(i)} cy={y(v)} r={hover?.i === i ? 4 : 2.5} fill={color} stroke="var(--panel)" strokeWidth={hover?.i === i ? 2 : 1} />
                  ) : null,
                )}
              </g>
            );
          })}

        {scatter &&
          spec.points.map((s, si) => (
            <g key={si} fill={seriesColor(si)} fillOpacity={0.8}>
              {s.values.map((p, i) => (
                <circle key={i} cx={xScatter(p[0])} cy={y(p[1])} r={hover?.s === si && hover.i === i ? MARK : 3.5} />
              ))}
            </g>
          ))}

        <line x1={padLeft} x2={width - padRight} y1={baseline} y2={baseline} stroke="var(--chart-axis)" strokeWidth={1} />
      </svg>
      {tip}
    </div>
  );
};

const PieChart: React.FC<{ spec: ChartSpec; label: string }> = ({ spec, label }) => {
  const [ref, width] = useWidth<HTMLDivElement>();
  const [hover, setHover] = useState<number | null>(null);
  const values = spec.series[0].values;
  const total = values.reduce((a, b) => a + b, 0);
  const height = 210;
  const r = Math.min(width / 2 - 8, height / 2 - 8);
  const cx = width / 2;
  const cy = height / 2;

  let angle = 0;
  const slices = values.map((v, i) => {
    const from = angle;
    angle += (v / total) * Math.PI * 2;
    return { v, i, from, to: angle };
  });
  const active = hover != null ? slices[hover] : null;
  const mid = active ? (active.from + active.to) / 2 : 0;
  const tipLeft = active ? Math.min(Math.max(cx + r * 0.6 * Math.sin(mid), 90), width - 90) : 0;
  const tipTop = active ? Math.max(0, cy - r * 0.6 * Math.cos(mid) - 20) : 0;

  return (
    <div ref={ref} className="relative">
      <svg width={width} height={height} role="img" aria-label={label} className="block" style={{ touchAction: 'pan-y' }} onPointerLeave={(e) => e.pointerType === 'mouse' && setHover(null)}>
        {slices
          .filter((s) => s.v > 0)
          .map((s) =>
            s.to - s.from >= Math.PI * 2 - 1e-9 ? (
              <circle key={s.i} cx={cx} cy={cy} r={r} fill={seriesColor(s.i)} onPointerEnter={() => setHover(s.i)} onPointerDown={() => setHover(s.i)} />
            ) : (
              <path
                key={s.i}
                d={slicePath(cx, cy, r, s.from, s.to)}
                fill={seriesColor(s.i)}
                stroke="var(--panel)"
                strokeWidth={hover === s.i ? 3 : 1.5}
                onPointerEnter={() => setHover(s.i)}
                onPointerDown={() => setHover(s.i)}
              />
            ),
          )}
      </svg>
      {active && (
        <Tooltip
          left={tipLeft}
          top={tipTop}
          title={spec.labels[active.i]}
          rows={[{ color: seriesColor(active.i), name: formatValue((active.v / total) * 100, '%'), value: formatValue(active.v, spec.unit) }]}
        />
      )}
    </div>
  );
};

/** Gli stessi dati del grafico in una tabella (al massimo TABLE_ROWS righe). */
const DataTable: React.FC<{ spec: ChartSpec }> = ({ spec }) => {
  const unit = spec.unit ? ` (${spec.unit})` : '';
  let head: string[];
  let rows: string[][];
  if (spec.type === 'scatter') {
    head = ['Serie', spec.xLabel || 'x', `${spec.yLabel || 'y'}${unit}`];
    rows = spec.points.flatMap((s) => s.values.map((p) => [s.name, formatValue(p[0], ''), formatValue(p[1], spec.unit)]));
  } else if (spec.type === 'pie') {
    const total = spec.series[0].values.reduce((a, b) => a + b, 0);
    head = ['Voce', `${spec.series[0].name}${unit}`, 'Quota'];
    rows = spec.labels.map((l, i) => [l, formatValue(spec.series[0].values[i], spec.unit), formatValue((spec.series[0].values[i] / total) * 100, '%')]);
  } else {
    head = [spec.xLabel || 'Etichetta', ...spec.series.map((s) => `${s.name}${unit}`)];
    rows = spec.labels.map((l, i) => [l, ...spec.series.map((s) => formatValue(s.values[i], spec.unit))]);
  }
  const shown = rows.slice(0, TABLE_ROWS);
  return (
    <div tabIndex={0} role="group" aria-label="Dati del grafico" className="overflow-x-auto max-h-72 overflow-y-auto rounded-xl border border-border">
      <table className="min-w-full w-max text-left text-xs border-collapse">
        <thead className="bg-panel/70 text-fg font-semibold sticky top-0">
          <tr>
            {head.map((h, i) => (
              <th key={i} scope="col" className="px-3 py-1.5 font-medium text-accent-text">
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="text-fg/90">
          {shown.map((r, i) => (
            <tr key={i} className="border-t border-border/60">
              {r.map((c, j) => (
                <td key={j} className="px-3 py-1 tabular-nums">
                  {c}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      {rows.length > shown.length && <p className="px-3 py-1.5 text-xs text-fg-muted">… altre {rows.length - shown.length} righe non mostrate.</p>}
    </div>
  );
};
