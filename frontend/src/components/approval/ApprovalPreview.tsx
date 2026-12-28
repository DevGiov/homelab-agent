// Ciò che la richiesta farebbe partire, parola per parola: il comando, il codice o il testo che uscirebbe.
import React from 'react';
import { Terminal } from 'lucide-react';
import { alwaysAsks, isThingApproval } from '../../utils/onceApproval';
import { shownPrefix, type ApprovalRequestInfo } from '../../utils/approvalCard';
import { describeDestination, parseFlowCapability } from '../../utils/sensitivity';
import { SensitivityChip } from '../sensitivity/SensitivityChip';

export const ApprovalPreview: React.FC<{ request: ApprovalRequestInfo }> = ({ request }) => {
  const { toolName, argumentsData, commandPreview, commandPrefix } = request;
  const flow = parseFlowCapability(commandPrefix);
  // La frase di un'azione su una cosa della casa è già la domanda
  const preview = isThingApproval(toolName, commandPrefix)
    ? null
    : commandPreview || (argumentsData?.command as string) || (argumentsData?.cmd as string) || null;
  // Codice (es. python_interpreter fuori sandbox) invece di un comando shell
  const isCode = !argumentsData?.command && !argumentsData?.cmd && typeof argumentsData?.code === 'string';
  // Il brief di un agente esterno esce verso di lui
  const goesOut = Boolean(flow) || alwaysAsks(toolName);
  const prefix = goesOut ? null : shownPrefix(commandPrefix, preview);
  if (!preview && !flow) return null;

  return (
    <>
      {/* Uscita di dati: dove andrebbero e con quale etichetta */}
      {flow && (
        <div className="flex flex-wrap items-center gap-2 text-xs text-fg">
          <span>
            Destinazione: <strong>{describeDestination(flow.destination)}</strong>
          </span>
          <SensitivityChip tag={{ label: flow.label }} always />
        </div>
      )}
      {preview && (
        <div className="rounded-lg border border-border/80 bg-bg/60 p-2.5 font-mono text-xs">
          <div className="flex flex-wrap items-center justify-between gap-x-2 mb-1 text-fg-muted select-none">
            <span className="flex items-center gap-1.5">
              <Terminal size={12} className="text-accent-text" aria-hidden="true" />
              {goesOut ? 'Testo che uscirebbe:' : isCode ? 'Codice proposto:' : 'Comando shell proposto:'}
            </span>
            {prefix && (
              <span className="[overflow-wrap:anywhere]">
                Prefisso: <code className="text-emerald-300 font-semibold">{prefix}</code>
              </span>
            )}
          </div>
          {/* Con il focus: un testo lungo si scorre anche da tastiera */}
          <div tabIndex={0} className="max-h-48 overflow-y-auto whitespace-pre-wrap break-all select-all font-semibold text-emerald-400">
            {goesOut || isCode ? preview : `$ ${preview}`}
          </div>
        </div>
      )}
    </>
  );
};
