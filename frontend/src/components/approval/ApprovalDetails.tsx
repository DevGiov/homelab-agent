// Tutto ciò che non serve per decidere in un colpo d'occhio: tool, motivi, parere del revisore, parametri, scadenza, id.
import React from 'react';
import type { ApprovalRequestInfo } from '../../utils/approvalCard';
import { splitApprovalReasons } from '../../utils/approvalCard';
import { AutoReviewNote } from '../security/AutoReviewNote';

export const ApprovalDetails: React.FC<{ request: ApprovalRequestInfo; deadline?: string | null }> = ({ request, deadline }) => {
  const { toolName, argumentsData, riskReason, autoReview, requestId } = request;
  const { reasons, notices, dataExit } = splitApprovalReasons(riskReason);
  const all = [...reasons, ...notices, ...(dataExit ? [`Uscita di dati: ${dataExit}`] : [])];

  return (
    <div className="stack-y-2 text-xs text-fg-muted [overflow-wrap:anywhere]" data-testid="approval-details">
      <p>
        Tool: <code className="font-mono text-fg">{toolName}</code>
      </p>
      {all.length > 0 && (
        <ul className="stack-y-1">
          {all.map((reason, i) => (
            <li key={i}>{reason}</li>
          ))}
        </ul>
      )}
      <AutoReviewNote review={autoReview} />
      {argumentsData && Object.keys(argumentsData).length > 0 && (
        <pre tabIndex={0} className="rounded-lg border border-border bg-panel/90 p-2.5 font-mono overflow-auto max-h-48">
          {JSON.stringify(argumentsData, null, 2)}
        </pre>
      )}
      {deadline && <p>{deadline}</p>}
      <p className="font-mono">ID: {requestId}</p>
    </div>
  );
};
