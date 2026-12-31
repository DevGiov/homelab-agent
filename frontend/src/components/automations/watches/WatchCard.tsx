import React, { useId, useState } from 'react';
import { ExternalLink, Loader2, Moon, Pause, Play, RefreshCw, Trash2, TriangleAlert } from 'lucide-react';
import type { Watch, WatchFound } from '../../../api/watches';
import { STATUS_FILL } from '../../../theme/statusFill';
import { relativeTime } from '../../../utils/relativeTime';
import { touchButtonClass, touchFieldClass } from '../../settings/touchStyles';
import { STATUS_LABELS, dayText, everyChoices, everyText, expiresSoon, lastCheckText, nextCheckText } from './watchText';

export interface WatchActions {
  check: (watch: Watch) => void;
  setActive: (watch: Watch, active: boolean) => void;
  setEvery: (watch: Watch, minutes: number) => void;
  renew: (watch: Watch) => void;
  remove: (watch: Watch) => void;
}

interface WatchCardProps {
  watch: Watch;
  /** Ha trovato qualcosa dall'ultima volta che si è aperta la scheda. */
  isNew: boolean;
  busy: boolean;
  actions: WatchActions;
}

const SHOWN = 3;

const Found: React.FC<{ item: WatchFound; field: string }> = ({ item, field }) => (
  <li className="text-xs leading-relaxed [overflow-wrap:anywhere]">
    <span className="text-fg">«{item.title}»</span>
    <span className="text-fg-muted">
      {item.value !== null && ` · ${[field, item.value.toLocaleString('it-IT'), item.currency].filter(Boolean).join(' ')}`}
      {item.other_currency && ' (altra valuta, limite non verificato)'}
      {item.url ? (
        <>
          {' · '}
          <a href={item.url} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 text-accent-text hover:underline">
            {item.site}
            <ExternalLink size={11} aria-hidden />
          </a>
        </>
      ) : (
        item.site && ` · ${item.site}`
      )}
      {item.told_at && ` · ${item.at_creation ? "c'era già" : relativeTime(item.told_at)}`}
    </span>
  </li>
);

export const WatchCard: React.FC<WatchCardProps> = ({ watch, isNew, busy, actions }) => {
  const id = useId();
  const [allShown, setAllShown] = useState(false);
  const active = watch.status === 'active';
  const last = lastCheckText(watch);
  const found = allShown ? watch.found : watch.found.slice(0, SHOWN);
  const more = watch.found.length - SHOWN;

  return (
    <li aria-labelledby={`${id}-title`} className="rounded-2xl border border-border bg-panel p-4 flex flex-col gap-3 min-w-0">
      <div className="flex items-start justify-between gap-2">
        <h4 id={`${id}-title`} className="text-sm font-semibold text-fg min-w-0 [overflow-wrap:anywhere]">
          {watch.what}
        </h4>
        <div className="flex items-center gap-1.5 shrink-0">
          {isNew && <span className={`px-1.5 py-px rounded-full text-xs font-semibold ${STATUS_FILL.danger}`}>Nuovo</span>}
          <span className={`px-2 py-px rounded-full border text-xs ${active ? 'border-emerald-500/40 text-emerald-300' : 'border-border text-fg-muted'}`}>
            {STATUS_LABELS[watch.status]}
          </span>
        </div>
      </div>

      <dl className="text-xs text-fg-muted leading-relaxed grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 [overflow-wrap:anywhere]">
        <dt>Avviso se</dt>
        <dd className="text-fg">{watch.rule || "c'è qualcosa di nuovo"}</dd>
        <dt>Ultimo controllo</dt>
        <dd className="text-fg">
          {last ?? 'non ancora'}
          {watch.last_detail && <span className="text-fg-muted"> (nota: «{watch.last_detail}»)</span>}
        </dd>
        {active && (
          <>
            <dt>Prossimo</dt>
            <dd className="text-fg">{nextCheckText(watch.next_check_at)}</dd>
          </>
        )}
        <dt>{watch.status === 'expired' ? 'Scaduto il' : 'Fino al'}</dt>
        <dd className="text-fg">
          {dayText(watch.expires_at)}
          {watch.status !== 'expired' && expiresSoon(watch.expires_at) && (
            <button
              type="button"
              disabled={busy}
              onClick={() => actions.renew(watch)}
              className="ml-2 min-h-8 px-1 text-accent-text underline cursor-pointer disabled:opacity-50"
            >
              Rinnova
            </button>
          )}
        </dd>
      </dl>

      {(watch.reason || (active && watch.failures >= SHOWN) || watch.undelivered) && (
        <p className="text-xs text-amber-300 flex items-start gap-1.5 [overflow-wrap:anywhere]">
          <TriangleAlert size={14} className="shrink-0 mt-px" aria-hidden />
          <span>
            {watch.reason
              ? `Si è fermato da solo: ${watch.reason}.`
              : watch.undelivered
                ? "Telegram non ha risposto: l'ultimo messaggio è solo qui."
                : `Non riesce a controllare da ${watch.failures} volte. Continuo a provare.`}
          </span>
        </p>
      )}

      {watch.held_until && (
        <p className="text-xs text-fg-muted flex items-start gap-1.5">
          <Moon size={14} className="shrink-0 mt-px" aria-hidden />
          <span>C'è qualcosa in attesa: te lo scrivo alle {watch.held_until}.</span>
        </p>
      )}

      {watch.found.length > 0 && (
        <div className="stack-y-1">
          <h5 className="text-xs font-semibold text-fg-muted">Trovato</h5>
          <ul className="stack-y-1">
            {found.map((item, n) => (
              <Found key={`${item.told_at}-${n}`} item={item} field={watch.field} />
            ))}
          </ul>
          {more > 0 && (
            <button type="button" onClick={() => setAllShown((v) => !v)} className="min-h-8 text-xs text-accent-text underline cursor-pointer">
              {allShown ? 'Mostra meno' : `Mostra altri ${more}`}
            </button>
          )}
        </div>
      )}

      {watch.unjudged.length > 0 && (
        <div className="stack-y-1">
          <h5 className="text-xs font-semibold text-fg-muted">Non valutabili: guardale tu</h5>
          <ul className="stack-y-1">
            {watch.unjudged.map((item, n) => (
              <Found key={`${item.title}-${n}`} item={item} field={watch.field} />
            ))}
          </ul>
        </div>
      )}

      <details className="text-xs text-fg-muted">
        <summary className="cursor-pointer py-2 w-fit">Come cerca</summary>
        <pre className="mt-1 p-2 rounded-lg bg-bg/50 border border-border whitespace-pre-wrap [overflow-wrap:anywhere] font-mono">
          {watch.tool}
          {'\n'}
          {JSON.stringify(watch.args, null, 1)}
        </pre>
      </details>

      <div className="mt-auto flex flex-wrap items-center gap-2">
        {active && (
          <button type="button" disabled={busy} onClick={() => actions.check(watch)} className={touchButtonClass}>
            {busy ? <Loader2 size={14} className="animate-spin" aria-hidden /> : <RefreshCw size={14} aria-hidden />}
            Controlla adesso
          </button>
        )}
        <button type="button" disabled={busy} onClick={() => actions.setActive(watch, !active)} className={touchButtonClass}>
          {active ? <Pause size={14} aria-hidden /> : <Play size={14} aria-hidden />}
          {active ? 'Pausa' : 'Riprendi'}
        </button>
        <select
          aria-label={`Ogni quanto controllare: ${watch.what}`}
          value={watch.every_minutes}
          disabled={busy}
          onChange={(e) => actions.setEvery(watch, Number(e.target.value))}
          className={`${touchFieldClass} flex-1 basis-32`}
        >
          {everyChoices(watch).map((minutes) => (
            <option key={minutes} value={minutes}>
              {everyText(minutes)}
            </option>
          ))}
        </select>
        <button
          type="button"
          disabled={busy}
          onClick={() => actions.remove(watch)}
          aria-label={`Elimina l'avviso ${watch.what}`}
          title="Elimina"
          className={`${touchButtonClass} min-w-10`}
        >
          <Trash2 size={14} aria-hidden />
        </button>
      </div>
    </li>
  );
};
