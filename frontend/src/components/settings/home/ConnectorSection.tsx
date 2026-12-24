import React, { useEffect, useState } from 'react';
import { Loader2, PlugZap } from 'lucide-react';
import { testConnector, type Connector, type ConnectorTest } from '../../../api/connectors';
import { useConfirm } from '../../../hooks/useConfirm';
import { useFeedback } from '../../../hooks/useFeedback';
import { formatApiError } from '../../../utils/error';
import { ConfirmDialog } from '../../ConfirmDialog';
import { FeedbackLine } from '../FeedbackLine';
import { touchButtonClass, touchPrimaryClass } from '../touchStyles';
import { ThingList } from './ThingList';
import { useThings } from './useThings';

const count = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

function testText(result: ConnectorTest): string {
  if (!result.ok) return result.error ?? 'La prova non è riuscita.';
  return `Risponde: ${count(result.resources, 'cosa', 'cose')} in ${count(result.areas, 'stanza', 'stanze')}, in ${result.latency_ms} ms.`;
}

interface ConnectorSectionProps {
  connector: Connector;
  onOpenAutomations: () => void;
}

/** Un servizio con le sue cose: se è configurato, la prova e l'elenco da accendere. */
export const ConnectorSection: React.FC<ConnectorSectionProps> = ({ connector, onOpenAutomations }) => {
  const { feedback, notify } = useFeedback();
  const { confirm, dialog } = useConfirm();
  // Senza indirizzo e senza cose in tabella non c'è niente da leggere
  const listed = connector.configured || connector.things > 0;
  const [testing, setTesting] = useState(false);
  const [test, setTest] = useState<{ ok: boolean; text: string } | null>(null);

  // La scheda si chiude con una domanda aperta: la risposta è no
  const { onAnswer } = dialog;
  useEffect(() => () => onAnswer(false), [onAnswer]);

  const runTest = async () => {
    setTesting(true);
    setTest(null);
    try {
      const result = await testConnector(connector.id);
      setTest({ ok: result.ok, text: testText(result) });
    } catch (err) {
      setTest({ ok: false, text: formatApiError(err) });
    } finally {
      setTesting(false);
    }
  };

  return (
    <section aria-label={connector.name} className="stack-y-3">
      <ConfirmDialog {...dialog} />
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-sm font-semibold text-fg">{connector.name}</h3>
        {connector.configured && (
          <button type="button" onClick={runTest} disabled={testing} className={touchButtonClass}>
            {testing ? <Loader2 size={14} className="animate-spin" aria-hidden="true" /> : <PlugZap size={14} aria-hidden="true" />}
            Prova
          </button>
        )}
      </div>

      {test && (
        <p role="status" className={`text-xs [overflow-wrap:anywhere] ${test.ok ? 'text-emerald-300' : 'text-rose-300'}`}>
          {test.text}
        </p>
      )}

      {!connector.configured && (
        <div className="rounded-xl border border-border bg-panel/60 p-3 stack-y-2">
          <p className="text-xs text-fg-muted leading-relaxed">
            Non è ancora configurato: mancano l'indirizzo e il token di accesso. Si mettono in Automazioni, scheda «Integrazioni
            &amp; Servizi», alla voce {connector.name}.
          </p>
          <button type="button" onClick={onOpenAutomations} className={touchPrimaryClass}>
            Apri le automazioni
          </button>
        </div>
      )}

      {listed && <ConnectorThings connectorId={connector.id} notify={notify} confirm={confirm} feedback={feedback} />}
    </section>
  );
};

const ConnectorThings: React.FC<{
  connectorId: string;
  notify: ReturnType<typeof useFeedback>['notify'];
  confirm: ReturnType<typeof useConfirm>['confirm'];
  feedback: ReturnType<typeof useFeedback>['feedback'];
}> = ({ connectorId, notify, confirm, feedback }) => {
  const { view, saving, loading, loadError, load, apply } = useThings(connectorId, notify, confirm);

  return (
    <>
      <FeedbackLine feedback={feedback} />
      {loadError && (
        <div role="alert" className="rounded-lg border border-rose-800/60 bg-rose-950/40 p-2.5 text-xs text-rose-300 stack-y-2">
          <p className="[overflow-wrap:anywhere]">Cose non caricate: {loadError}</p>
          <button type="button" onClick={load} className={touchButtonClass}>
            Riprova
          </button>
        </div>
      )}
      {view ? (
        <ThingList view={view} saving={saving} loading={loading} onReload={load} onApply={apply} confirm={confirm} />
      ) : (
        loading && (
          <p className="flex items-center gap-2 text-xs text-fg-muted">
            <Loader2 size={13} className="animate-spin" aria-hidden="true" /> Leggo le cose...
          </p>
        )
      )}
    </>
  );
};
