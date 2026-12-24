import React from 'react';

interface ToggleProps {
  checked: boolean;
  onChange: (checked: boolean) => void;
  /** Colore della traccia quando è attivo, es. `peer-checked:bg-emerald-500`. */
  activeClass?: string;
  size?: 'sm' | 'md';
  disabled?: boolean;
  title?: string;
  /** Nome accessibile dell'interruttore: senza, un lettore di schermo non sa cosa accende. */
  label?: string;
  /** Per legarlo a un'etichetta visibile fuori dall'interruttore. */
  id?: string;
  /** Id del testo che lo spiega. */
  describedBy?: string;
  /** Classi in più sull'etichetta, es. per allargare l'area toccabile. */
  className?: string;
}

/** Interruttore on/off con i colori del tema. */
export const Toggle: React.FC<ToggleProps> = ({ checked, onChange, activeClass = 'peer-checked:bg-accent', size = 'md', disabled, title, label, id, describedBy, className = '' }) => {
  const track = size === 'sm' ? 'w-8 h-4 after:h-3 after:w-3' : 'w-9 h-5 after:h-4 after:w-4';
  return (
    <label className={`relative inline-flex items-center cursor-pointer ${disabled ? 'opacity-50 pointer-events-none' : ''} ${className}`} title={title}>
      <input
        id={id}
        type="checkbox"
        checked={checked}
        disabled={disabled}
        onChange={(e) => onChange(e.target.checked)}
        aria-label={label}
        aria-describedby={describedBy}
        className="sr-only peer"
      />
      <div
        className={`${track} bg-border rounded-full peer peer-checked:after:translate-x-full after:content-[''] after:absolute after:top-[2px] after:left-[2px] after:bg-white after:rounded-full after:shadow-xs after:transition-all peer-focus-visible:ring-2 peer-focus-visible:ring-accent ${activeClass}`}
      />
    </label>
  );
};
