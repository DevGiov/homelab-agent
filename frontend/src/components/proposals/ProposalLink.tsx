import React from 'react';
import { ArrowRight } from 'lucide-react';
import { navigate } from '../../hooks/useRoute';
import { formatRoute, isPlainClick, type Route } from '../../utils/route';

/** Un link dentro l'app: il clic semplice non ricarica la pagina. `open` sostituisce la navigazione. */
export const ProposalLink: React.FC<{ route: Route; open?: () => void; children: React.ReactNode }> = ({ route, open, children }) => (
  <a
    href={formatRoute(route)}
    onClick={(e) => {
      if (!isPlainClick(e)) return;
      e.preventDefault();
      if (open) open();
      else navigate(route);
    }}
    className="inline-flex items-center gap-1 min-h-10 min-w-0 max-w-full font-semibold text-accent-text underline underline-offset-2 [overflow-wrap:anywhere]"
  >
    {children} <ArrowRight size={13} aria-hidden="true" className="shrink-0" />
  </a>
);
