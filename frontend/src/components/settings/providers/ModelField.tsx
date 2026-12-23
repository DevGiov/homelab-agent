import React, { useId, useRef, useState } from 'react';
import { AlertTriangle, Check } from 'lucide-react';
import { inputClass } from './providerStyles';

/** La voce che lascia il campo vuoto: il provider usa il modello che ha in memoria. */
export const NO_MODEL_LABEL = 'Nessuno: usa il modello caricato';

interface ModelFieldProps {
  id: string;
  value: string;
  onChange: (value: string) => void;
  /** I modelli del provider, dal catalogo. */
  options: string[];
  disabled?: boolean;
  /** Cosa vuol dire il campo vuoto. */
  emptyLabel?: string;
  'aria-describedby'?: string;
}

/**
 * Un modello di un provider: una lista con ricerca dei modelli del catalogo, con in testa la voce vuota. Si può anche
 * scrivere un nome fuori elenco (un modello non ancora nel catalogo), ma allora un avviso dice che non c'è.
 */
export const ModelField: React.FC<ModelFieldProps> = ({ id, value, onChange, options, disabled, emptyLabel = NO_MODEL_LABEL, ...rest }) => {
  const listId = useId();
  const [open, setOpen] = useState(false);
  // Finché non si scrive la lista è intera, anche se il campo ha già un modello
  const [typed, setTyped] = useState(false);
  const [active, setActive] = useState(-1);
  const inputRef = useRef<HTMLInputElement>(null);

  const needle = typed ? value.trim().toLowerCase() : '';
  const matches = options.filter((m) => m.toLowerCase().includes(needle));
  // La voce «Nessuno» è la prima: il suo valore è la stringa vuota
  const entries = [{ value: '', label: emptyLabel }, ...matches.map((m) => ({ value: m, label: m }))];
  const optionId = (i: number) => `${listId}-${i}`;

  const choose = (next: string) => {
    onChange(next);
    setTyped(false);
    setOpen(false);
    setActive(-1);
  };

  const onKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      setOpen(true);
      setActive((a) => (e.key === 'ArrowDown' ? Math.min(a + 1, entries.length - 1) : Math.max(a - 1, 0)));
    } else if (e.key === 'Enter' && open && active >= 0) {
      e.preventDefault();
      choose(entries[active].value);
    } else if (e.key === 'Escape' && open) {
      // Chiude la lista, non la finestra delle impostazioni
      e.stopPropagation();
      setOpen(false);
    }
  };

  const unlisted = value !== '' && options.length > 0 && !options.includes(value);

  return (
    <div className="relative">
      <input
        ref={inputRef}
        id={id}
        type="text"
        role="combobox"
        aria-expanded={open}
        aria-controls={listId}
        aria-autocomplete="list"
        aria-activedescendant={open && active >= 0 ? optionId(active) : undefined}
        aria-describedby={rest['aria-describedby']}
        value={value}
        placeholder={emptyLabel}
        disabled={disabled}
        autoComplete="off"
        spellCheck={false}
        onChange={(e) => {
          onChange(e.target.value);
          setTyped(true);
          setOpen(true);
          setActive(-1);
        }}
        onFocus={() => setOpen(true)}
        onBlur={() => {
          setOpen(false);
          setTyped(false);
        }}
        onKeyDown={onKeyDown}
        className={`${inputClass} font-mono`}
      />
      {open && !disabled && (
        <ul
          id={listId}
          role="listbox"
          aria-label="Modelli del provider"
          // Il clic su una voce non deve togliere il focus al campo prima di essere registrato
          onMouseDown={(e) => e.preventDefault()}
          className="absolute z-20 mt-1 w-full max-h-48 overflow-y-auto rounded-lg border border-border bg-panel shadow-xl py-1 custom-scrollbar"
        >
          {entries.map((entry, i) => (
            <li
              key={entry.value || '__none__'}
              id={optionId(i)}
              role="option"
              aria-selected={entry.value === value}
              onClick={() => choose(entry.value)}
              className={`flex items-center gap-2 px-2.5 py-1.5 text-xs cursor-pointer [overflow-wrap:anywhere] ${
                i === active ? 'bg-accent/15 text-fg' : 'text-fg-muted hover:bg-panel-header/70 hover:text-fg'
              } ${entry.value === '' ? 'italic' : 'font-mono'}`}
            >
              <span className="min-w-0 flex-1">{entry.label}</span>
              {entry.value === value && <Check size={12} className="shrink-0 text-accent-text" aria-hidden="true" />}
            </li>
          ))}
          {matches.length === 0 && options.length > 0 && typed && (
            <li role="presentation" className="px-2.5 py-1.5 text-xs text-fg-muted italic">
              Nessun modello trovato
            </li>
          )}
        </ul>
      )}
      {unlisted && (
        <p role="status" className="mt-1 flex items-start gap-1.5 text-xs text-amber-300">
          <AlertTriangle size={12} className="shrink-0 mt-0.5" aria-hidden="true" />
          <span className="[overflow-wrap:anywhere]">«{value}» non è nell'elenco del provider: verrà usato così com'è.</span>
        </p>
      )}
    </div>
  );
};
