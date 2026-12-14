import React from 'react';
import { navigate } from '../../hooks/useRoute';
import { formatRoute, isPlainClick, type Route } from '../../utils/route';

/** "Dettagli": la pagina del task (W17). Un link vero: Ctrl o Cmd lo aprono in una scheda nuova. */
export const TaskDetailsLink: React.FC<{ taskId: string; className?: string }> = ({ taskId, className = '' }) => {
  const route: Route = { view: 'task', taskId };
  return (
    <a
      href={formatRoute(route)}
      onClick={(e) => {
        if (!isPlainClick(e)) return;
        e.preventDefault();
        navigate(route);
      }}
      className={`text-xs text-accent-text underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-accent ${className}`}
    >
      Dettagli
    </a>
  );
};
