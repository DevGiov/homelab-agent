import React, { useCallback, useEffect, useRef, useState } from 'react';
import { BellRing, TriangleAlert } from 'lucide-react';
import { changeWatch, checkWatchNow, deleteWatch, listWatches, markWatchesSeen, type Watch } from '../../../api/watches';
import type { Confirm } from '../../../hooks/useConfirm';
import type { Notify } from '../../../hooks/useFeedback';
import { notifyWatchesChanged } from '../../../hooks/useUnreadWatches';
import { formatApiError } from '../../../utils/error';
import { touchButtonClass } from '../../settings/touchStyles';
import { WatchCard, type WatchActions } from './WatchCard';
import { everyText, quietText } from './watchText';

export const WATCHES_REFRESH_MS = 30_000;

interface WatchesTabProps {
  notify: Notify;
  confirm: Confirm;
}

const checkedText = (watch: Watch) =>
  watch.last_outcome === 'found'
    ? 'Ha trovato qualcosa.'
    : watch.last_outcome === 'failed'
      ? 'Il controllo non è riuscito: riproverò.'
      : watch.last_outcome === 'waiting_model'
        ? 'Ci sono risultati da valutare: aspetto il modello locale.'
        : watch.status === 'halted'
          ? `L'avviso si è fermato: ${watch.reason}.`
          : 'Controllato.';

/** Gli avvisi: che cosa si tiene d'occhio, ogni quanto, che cosa si è trovato. Aprirla vuol dire averli visti. */
export const WatchesTab: React.FC<WatchesTabProps> = ({ notify, confirm }) => {
  const [watches, setWatches] = useState<Watch[] | null>(null);
  const [running, setRunning] = useState(true);
  const [quietHours, setQuietHours] = useState('');
  const [failed, setFailed] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  // Restano segnati finché la scheda è aperta, anche se per il server si sono già visti
  const [fresh, setFresh] = useState<ReadonlySet<string>>(new Set());
  const mounted = useRef(true);

  const load = useCallback(async () => {
    try {
      const res = await listWatches();
      if (!mounted.current) return;
      setWatches(res.watches);
      setRunning(res.running);
      setQuietHours(res.quiet_hours);
      setFailed(false);
      const unread = res.watches.filter((w) => w.unread > 0).map((w) => w.id);
      if (unread.length === 0 || document.visibilityState === 'hidden') return;
      setFresh((before) => new Set([...before, ...unread]));
      await markWatchesSeen();
      notifyWatchesChanged();
    } catch {
      if (mounted.current) setFailed(true);
    }
  }, []);

  useEffect(() => {
    mounted.current = true;
    void load();
    const timer = setInterval(load, WATCHES_REFRESH_MS);
    return () => {
      mounted.current = false;
      clearInterval(timer);
    };
  }, [load]);

  const act = async (watch: Watch, work: () => Promise<Watch>, done: (w: Watch) => string) => {
    setBusy(watch.id);
    try {
      const updated = await work();
      setWatches((all) => all && all.map((w) => (w.id === updated.id ? updated : w)));
      const bad = done === checkedText && (updated.last_outcome === 'failed' || updated.status === 'halted');
      notify(bad ? 'error' : 'success', done(updated));
      void load();
    } catch (err) {
      notify('error', formatApiError(err, "L'avviso non è cambiato."));
      void load();
    } finally {
      setBusy(null);
    }
  };

  const actions: WatchActions = {
    check: (watch) => void act(watch, () => checkWatchNow(watch.id), checkedText),
    setActive: (watch, active) =>
      void act(watch, () => changeWatch(watch.id, { status: active ? 'active' : 'paused' }), () => (active ? 'Avviso ripreso.' : 'Avviso in pausa.')),
    setEvery: (watch, minutes) => void act(watch, () => changeWatch(watch.id, { every_minutes: minutes }), (w) => `Controllo ${everyText(w.every_minutes)}.`),
    renew: (watch) => void act(watch, () => changeWatch(watch.id, { renew: true }), () => 'Avviso rinnovato.'),
    remove: async (watch) => {
      if (!(await confirm({ message: `Eliminare l'avviso «${watch.what}»? Dimentica anche ciò che ha già trovato.` }))) return;
      setBusy(watch.id);
      try {
        await deleteWatch(watch.id);
        setWatches((all) => all && all.filter((w) => w.id !== watch.id));
        notify('success', 'Avviso eliminato.');
        notifyWatchesChanged();
      } catch (err) {
        notify('error', formatApiError(err));
      } finally {
        setBusy(null);
      }
    },
  };

  if (!watches) {
    if (!failed) return <p className="py-12 text-center text-xs text-fg-muted">Carico gli avvisi…</p>;
    return (
      <div role="alert" className="py-12 flex flex-col items-center gap-3 text-center text-xs text-fg-muted">
        <p>Non riesco a leggere gli avvisi.</p>
        <button type="button" onClick={() => void load()} className={touchButtonClass}>
          Riprova
        </button>
      </div>
    );
  }

  const quiet = quietText(quietHours);
  return (
    <div className="stack-y-4">
      {quiet && <p className="text-xs text-fg-muted leading-relaxed">{quiet}</p>}
      {!running && watches.length > 0 && (
        <p role="status" className="p-3 rounded-xl border border-amber-500/40 bg-amber-500/10 text-xs text-amber-300 flex items-start gap-2">
          <TriangleAlert size={14} className="shrink-0 mt-px" aria-hidden />
          Lo scheduler delle automazioni è spento, quindi nessun avviso controlla da solo. Si accende in Impostazioni.
        </p>
      )}
      {failed && (
        <p role="status" className="text-xs text-fg-muted">
          L'elenco potrebbe non essere aggiornato: il server non risponde.
        </p>
      )}
      {watches.length === 0 ? (
        <div className="text-center py-16 border border-dashed border-border rounded-2xl p-6 bg-panel/20">
          <BellRing className="mx-auto text-fg-muted mb-3" size={36} aria-hidden />
          <h4 className="text-sm font-semibold text-fg">Nessun avviso</h4>
          <p className="text-xs text-fg-muted mt-1 max-w-sm mx-auto leading-relaxed">
            Si creano in chat: «avvisami se esce un ThinkPad T480 sotto 200 euro», «dimmi se c'è un'allerta meteo a Lucca». Qui vedi
            che cosa tengo d'occhio e che cosa ho trovato.
          </p>
        </div>
      ) : (
        <ul className="grid grid-cols-1 lg:grid-cols-2 items-start gap-4">
          {watches.map((watch) => (
            <WatchCard key={watch.id} watch={watch} isNew={fresh.has(watch.id)} busy={busy === watch.id} actions={actions} />
          ))}
        </ul>
      )}
    </div>
  );
};
