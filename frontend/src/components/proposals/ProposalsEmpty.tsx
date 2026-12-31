import React, { lazy, useCallback, useEffect, useState } from 'react';
import { getPerceptionStatus, listSources } from '../../api/perception';
import { LazyBoundary } from '../LazyBoundary';
import { touchPrimaryClass } from '../settings/touchStyles';

const SettingsModal = lazy(() => import('../settings/SettingsModal').then((m) => ({ default: m.SettingsModal })));

type Why = 'off' | 'no-sources' | 'nothing';

/** Perché non c'è niente da decidere: l'ascolto è spento, non ha ancora nessuna fonte, o non ha trovato niente. */
export const ProposalsEmpty: React.FC = () => {
  const [why, setWhy] = useState<Why | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);

  const read = useCallback(async () => {
    try {
      const [status, sources] = await Promise.all([getPerceptionStatus(), listSources()]);
      setWhy(!status.enabled ? 'off' : sources.length === 0 ? 'no-sources' : 'nothing');
    } catch {
      setWhy('nothing');
    }
  }, []);

  useEffect(() => {
    void read();
  }, [read]);

  return (
    <div className="py-12 px-2 flex flex-col items-center gap-3 text-center text-xs text-fg-muted leading-relaxed">
      {why === 'off' && (
        <>
          <p className="max-w-sm">
            Con l'ascolto acceso, ciò che i tuoi dispositivi sentono e rilevano diventa proposte: cose da fare, appuntamenti,
            cose da ricordare. È spento: dai dispositivi non arriva niente. Le proposte dagli appunti e dalla revisione arrivano
            lo stesso.
          </p>
          <button type="button" onClick={() => setSettingsOpen(true)} className={touchPrimaryClass}>
            Apri le impostazioni dell'ascolto
          </button>
        </>
      )}
      {why === 'no-sources' && (
        <p className="max-w-sm">
          L'ascolto è acceso, ma nessun dispositivo o sensore ha ancora mandato qualcosa. Compare qui dopo il primo invio.
        </p>
      )}
      {why === 'nothing' && <p>Non c'è niente da decidere.</p>}
      {settingsOpen && (
        <LazyBoundary title="Errore nelle impostazioni" fallback={null}>
          <SettingsModal
            initialTab="perception"
            onClose={() => {
              setSettingsOpen(false);
              void read();
            }}
          />
        </LazyBoundary>
      )}
    </div>
  );
};
