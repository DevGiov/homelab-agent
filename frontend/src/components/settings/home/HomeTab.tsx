import React, { useCallback, useEffect, useState } from 'react';
import { Loader2 } from 'lucide-react';
import { listConnectors, type Connector } from '../../../api/connectors';
import { formatApiError } from '../../../utils/error';
import { touchButtonClass } from '../touchStyles';
import { ConnectorSection } from './ConnectorSection';
import { LEVELS, OFF_HELP, OFF_LABEL } from './levels';

/** «Casa e servizi»: quali cose l'agente può vedere e usare, e con che livello di conferma. */
export const HomeTab: React.FC<{ onOpenAutomations: () => void }> = ({ onOpenAutomations }) => {
  const [connectors, setConnectors] = useState<Connector[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setError(null);
    try {
      setConnectors(await listConnectors());
    } catch (err) {
      setError(formatApiError(err));
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  return (
    <div className="stack-y-4">
      <div className="stack-y-2 text-xs text-fg-muted leading-relaxed">
        <p>
          Qui scegli cosa l'agente può vedere e usare. Una cosa nuova è spenta. Quando ne accendi una parte dal livello
          consigliato per il suo tipo.
        </p>
        <dl className="stack-y-1">
          {[{ id: 'off', label: OFF_LABEL, help: OFF_HELP }, ...LEVELS].map((level) => (
            <div key={level.id}>
              <dt className="inline font-semibold text-fg">{level.label}: </dt>
              <dd className="inline">{level.help}</dd>
            </div>
          ))}
        </dl>
      </div>

      {error && (
        <div role="alert" className="rounded-lg border border-rose-800/60 bg-rose-950/40 p-2.5 text-xs text-rose-300 stack-y-2">
          <p className="[overflow-wrap:anywhere]">Servizi non caricati: {error}</p>
          <button type="button" onClick={load} className={touchButtonClass}>
            Riprova
          </button>
        </div>
      )}

      {!connectors && !error && (
        <p className="flex items-center gap-2 text-xs text-fg-muted">
          <Loader2 size={13} className="animate-spin" aria-hidden="true" /> Caricamento...
        </p>
      )}

      {connectors?.map((connector) => (
        <ConnectorSection key={connector.id} connector={connector} onOpenAutomations={onOpenAutomations} />
      ))}
    </div>
  );
};
