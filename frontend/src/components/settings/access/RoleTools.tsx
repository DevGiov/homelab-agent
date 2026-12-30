import React, { useId, useState } from 'react';
import type { RoleTool, ToolAccess } from '../../../api/roles';
import { touchButtonClass, touchFieldClass } from '../touchStyles';

/** Oltre questo numero di strumenti c'è il campo per cercarli. */
const SEARCH_FROM = 12;

const CHOICES: Array<{ value: ToolAccess | ''; label: string }> = [
  { value: '', label: 'No' },
  { value: 'ask', label: 'Chiede a te' },
  { value: 'free', label: 'Libero' },
];

interface RoleToolsProps {
  tools: RoleTool[];
  /** Gli strumenti del ruolo; anche quelli che ora non ci sono. */
  chosen: Record<string, ToolAccess>;
  /** Lo strumento che il server ha rifiutato. */
  problem: { tool: string; message: string } | null;
  onChange: (name: string, access: ToolAccess | undefined) => void;
}

/** Gli strumenti di un ruolo, per servizio, ognuno con «No / Chiede a te / Libero». */
export const RoleTools: React.FC<RoleToolsProps> = ({ tools, chosen, problem, onChange }) => {
  const id = useId();
  const [search, setSearch] = useState('');
  const missing = Object.keys(chosen).filter((name) => !tools.some((t) => t.name === name));
  const searchable = tools.length + missing.length > SEARCH_FROM;
  const wanted = search.trim().toLowerCase();
  const matches = (...texts: string[]) => !wanted || texts.join(' ').toLowerCase().includes(wanted);
  // Quello rifiutato si vede anche se la ricerca non lo trova
  const shown = tools.filter((t) => t.name === problem?.tool || matches(t.title, t.name, t.description, t.server ?? ''));
  const gone = missing.filter((name) => name === problem?.tool || matches(name));
  const servers = [...new Set(shown.map((t) => t.server))].sort((a, b) => Number(a !== null) - Number(b !== null));

  const refused = (name: string) =>
    problem?.tool === name && (
      <p role="alert" className="text-xs text-rose-300 [overflow-wrap:anywhere]">
        {problem.message}
      </p>
    );

  return (
    <div className="stack-y-2">
      <h4 className="text-xs font-semibold text-fg">Strumenti</h4>
      <p className="text-xs text-fg-muted leading-snug">
        «Libero»: parte da solo. «Chiede a te»: ti arriva una richiesta, e parte solo se la approvi.
      </p>
      {searchable && (
        <input
          type="search"
          aria-label="Cerca tra gli strumenti"
          placeholder="Cerca tra gli strumenti"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          onKeyDown={(e) => {
            // Invio non salva il ruolo; Esc svuota la ricerca senza chiudere le impostazioni
            if (e.key === 'Enter') e.preventDefault();
            if (e.key === 'Escape' && search) {
              e.preventDefault();
              setSearch('');
            }
          }}
          className={touchFieldClass}
        />
      )}
      {wanted && shown.length + gone.length === 0 && <p className="text-xs text-fg-muted">Nessuno strumento trovato.</p>}
      {servers.map((server) => (
        <div key={server ?? ''} role="group" aria-label={server ?? 'Web'} className="stack-y-2">
          <p className="text-xs font-semibold text-fg-muted [overflow-wrap:anywhere]">{server ?? 'Web'}</p>
          {tools.some((t) => t.server === server && t.one_way) && (
            <p className="text-xs text-amber-300">
              Dà dati che non può ricevere: dopo la prima lettura si ferma, nella stessa conversazione. Scegli il suo livello di riservatezza tra i server MCP.
            </p>
          )}
          {shown
            .filter((t) => t.server === server)
            .map((tool) => (
              <fieldset key={tool.name} className="min-w-0 rounded-lg border border-border p-2 stack-y-1.5">
                <legend className="max-w-full px-1 text-xs font-medium text-fg [overflow-wrap:anywhere]">{tool.title}</legend>
                {tool.description && (
                  <p className="text-xs text-fg-muted line-clamp-2 [overflow-wrap:anywhere]">{tool.description}</p>
                )}
                {tool.private && <p className="text-xs text-amber-300">Chi ha questo ruolo legge ciò che restituisce.</p>}
                <div className="flex flex-wrap gap-1">
                  {CHOICES.filter((c) => !c.value || tool.access.includes(c.value)).map((choice) => (
                    <label
                      key={choice.value}
                      className="relative inline-flex items-center justify-center min-h-10 px-3 rounded-lg border border-border text-xs text-fg cursor-pointer hover:bg-panel-hover has-checked:bg-accent has-checked:border-accent has-checked:text-accent-contrast has-focus-visible:outline-2 has-focus-visible:outline-offset-2 has-focus-visible:outline-accent"
                    >
                      <input
                        type="radio"
                        name={`${id}-${tool.name}`}
                        className="sr-only"
                        checked={(chosen[tool.name] ?? '') === choice.value}
                        onChange={() => onChange(tool.name, choice.value || undefined)}
                      />
                      {choice.label}
                    </label>
                  ))}
                </div>
                {chosen[tool.name] && !tool.access.includes(chosen[tool.name]) && !problem && (
                  <p className="text-xs text-amber-300">Era «Chiede a te», che ora non si può: scegli di nuovo.</p>
                )}
                {refused(tool.name)}
              </fieldset>
            ))}
        </div>
      ))}
      {gone.length > 0 && (
        <div role="group" aria-label="Strumenti non disponibili ora" className="stack-y-2">
          <p className="text-xs font-semibold text-fg-muted">Non disponibili ora (il loro servizio è spento)</p>
          {gone.map((name) => (
            <div key={name} className="rounded-lg border border-dashed border-border p-2 stack-y-1">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <p className="min-w-0 text-xs text-fg [overflow-wrap:anywhere]">
                  {name} <span className="text-fg-muted">· non disponibile ora · {chosen[name] === 'free' ? 'Libero' : 'Chiede a te'}</span>
                </p>
                <button type="button" onClick={() => onChange(name, undefined)} aria-label={`Togli ${name}`} className={touchButtonClass}>
                  Togli
                </button>
              </div>
              {refused(name)}
            </div>
          ))}
        </div>
      )}
    </div>
  );
};
