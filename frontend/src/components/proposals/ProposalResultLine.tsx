import React from 'react';
import { ArrowRight, Check } from 'lucide-react';
import type { ProposalResult } from '../../api/perception';
import { navigate } from '../../hooks/useRoute';
import { formatRoute, isPlainClick, viewRoute, type Route } from '../../utils/route';

interface Shown {
  text: string;
  link?: { label: string; route: Route; open?: () => void };
}

function shown(result: ProposalResult | null, onOpenConversation: (threadId: string) => void): Shown {
  switch (result?.kind) {
    case 'calendar_event':
      return { text: 'Messo in calendario.', link: { label: "Apri l'evento", route: { view: 'calendar', eventUid: result.uid } } };
    case 'memory':
      return {
        text: result.created ? 'Salvato in memoria.' : 'Era già in memoria.',
        link: { label: 'Apri la memoria', route: viewRoute('memory') },
      };
    case 'conversation':
      return {
        text: 'Conversazione avviata.',
        link: {
          label: 'Apri la conversazione',
          route: { view: 'chat', threadId: result.thread_id },
          open: () => onOpenConversation(result.thread_id),
        },
      };
    case 'acknowledged':
      return { text: 'Visto.' };
    default:
      return { text: 'Accettata.' };
  }
}

/** Cosa è successo accettando, con il link per andarci. */
export const ProposalResultLine: React.FC<{ result: ProposalResult | null; onOpenConversation: (threadId: string) => void }> = ({
  result,
  onOpenConversation,
}) => {
  const { text, link } = shown(result, onOpenConversation);
  return (
    <div className="flex flex-wrap items-center gap-x-3 text-xs">
      <p role="status" className="flex items-center gap-1.5 text-emerald-400 font-semibold">
        <Check size={14} aria-hidden="true" className="shrink-0" /> {text}
      </p>
      {link && (
        <a
          href={formatRoute(link.route)}
          onClick={(e) => {
            if (!isPlainClick(e)) return;
            e.preventDefault();
            if (link.open) link.open();
            else navigate(link.route);
          }}
          className="inline-flex items-center gap-1 min-h-10 font-semibold text-accent-text underline underline-offset-2"
        >
          {link.label} <ArrowRight size={13} aria-hidden="true" />
        </a>
      )}
    </div>
  );
};
