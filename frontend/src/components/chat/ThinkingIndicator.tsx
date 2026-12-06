import React from 'react';

interface ThinkingIndicatorProps {
  /** Cosa sta succedendo (il tool in corso, la riconnessione); senza, il testo generico. */
  label?: string;
}

export const ThinkingIndicator: React.FC<ThinkingIndicatorProps> = ({ label = 'Ragionamento ed esecuzione...' }) => (
  <div className="flex items-center gap-2 text-fg-muted py-0.5" role="status">
    <div className="flex stack-x-1">
      {[0, 150, 300].map((delay) => (
        <div
          key={delay}
          className="w-1.5 h-1.5 sm:w-2 sm:h-2 bg-accent rounded-full animate-bounce"
          style={{ animationDelay: `${delay}ms` }}
        />
      ))}
    </div>
    <span className="ml-1 text-xs font-sans">{label}</span>
  </div>
);
