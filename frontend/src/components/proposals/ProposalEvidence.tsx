import React from 'react';
import type { ProposalEvidence as Evidence } from '../../api/perception';
import { ProposalLink } from './ProposalLink';

interface ProposalEvidenceProps {
  evidence: Evidence[];
  onOpenConversation: (threadId: string) => void;
}

/** Le prove di una proposta della revisione: la frase, che cosa è andato male e la conversazione da cui viene. */
export const ProposalEvidence: React.FC<ProposalEvidenceProps> = ({ evidence, onOpenConversation }) => (
  <div className="stack-y-1">
    <p className="text-xs font-semibold text-fg">Dalle conversazioni</p>
    <ul aria-label="Dalle conversazioni" className="stack-y-2">
      {evidence.map(({ thread_id, title, quote, summary }, index) => (
        <li key={`${thread_id}-${index}`} className="border-l-2 border-border pl-2 min-w-0 text-xs">
          {quote && <blockquote className="italic text-fg [overflow-wrap:anywhere]">«{quote}»</blockquote>}
          {summary && <p className="text-fg-muted [overflow-wrap:anywhere]">{summary}</p>}
          <ProposalLink route={{ view: 'chat', threadId: thread_id }} open={() => onOpenConversation(thread_id)}>
            {title || 'Apri la conversazione'}
          </ProposalLink>
        </li>
      ))}
    </ul>
  </div>
);
