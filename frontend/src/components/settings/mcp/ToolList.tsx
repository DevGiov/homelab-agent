import React, { useState } from 'react';
import { ChevronDown, ChevronRight } from 'lucide-react';
import type { MCPTool, ToolRisk } from '../../../api/mcp';
import { Toggle } from '../../Toggle';
import { touchFieldClass } from '../touchStyles';

/** «Automatico», poi dal meno al più stretto. */
const RISKS: Array<[ToolRisk, string]> = [
  ['auto', 'Automatico'],
  ['view', 'Lettura'],
  ['free', 'Libero'],
  ['confirm', 'Conferma'],
  ['blocked', 'Bloccato'],
];

/** Oltre questo numero l'elenco si cerca e si divide in gruppi. */
const LONG = 12;

/** Nome del tool senza il prefisso del server, che la card mostra già. */
const shortName = (tool: MCPTool) => (tool.name.startsWith(`${tool.server}__`) ? tool.name.slice(tool.server.length + 2) : tool.name);

/** La parte del nome prima di `__` («horizon» per `horizon__trip_plan`); vuota se non c'è. */
const groupOf = (tool: MCPTool) => shortName(tool).split('__').slice(0, -1)[0] ?? '';

/** Ogni parola cercata sta nel nome o nella descrizione: «horizon plan» trova `horizon__trip_plan`. */
const matches = (tool: MCPTool, words: string[]) => {
  const text = `${tool.name} ${tool.description}`.toLowerCase();
  return words.every((word) => text.includes(word));
};

type ToolChange = (tool: MCPTool, change: { enabled: boolean; risk: ToolRisk }) => void;

const ToolRow: React.FC<{ tool: MCPTool; name: string; onToolChange: ToolChange }> = ({ tool, name, onToolChange }) => (
  <div className="px-3 py-1.5 flex flex-wrap items-center gap-2">
    <Toggle
      checked={tool.enabled}
      onChange={(enabled) => onToolChange(tool, { enabled, risk: tool.risk })}
      size="sm"
      title={tool.enabled ? 'Disattiva tool' : 'Attiva tool'}
      label={`Attivo: ${tool.name}`}
    />
    <div className="min-w-0 flex-1 basis-40">
      <div className="flex flex-wrap items-center gap-x-1.5">
        <span className={`font-mono text-xs [overflow-wrap:anywhere] ${tool.enabled ? 'text-fg' : 'text-fg-muted'}`} title={tool.name}>
          {name}
        </span>
        <span
          className={`text-xs px-1 rounded-sm border ${
            tool.access === 'view' ? 'text-emerald-300 border-emerald-500/30' : 'text-amber-300 border-amber-500/30'
          }`}
          title={tool.access === 'view' ? 'Eseguito senza conferma in modalità Normal' : 'Soggetto alle regole di approvazione'}
        >
          {tool.access === 'view' ? 'lettura' : 'esecuzione'}
        </span>
      </div>
      <p className="text-xs text-fg-muted truncate" title={tool.description}>
        {tool.description}
      </p>
    </div>
    <select
      value={tool.risk}
      onChange={(e) => onToolChange(tool, { enabled: tool.enabled, risk: e.target.value as ToolRisk })}
      className={`ml-auto min-h-8 bg-input-bg border border-input-border rounded-md px-1.5 py-0.5 text-xs focus:border-accent ${
        tool.risk === 'blocked' ? 'text-rose-400' : 'text-fg'
      }`}
      aria-label={`Conferma per ${tool.name}`}
      title="Rischio: Automatico usa la classificazione per nome"
    >
      {RISKS.map(([value, label]) => (
        <option key={value} value={value} className="bg-panel text-fg">
          {label}
        </option>
      ))}
    </select>
  </div>
);

/** I tool di un server. Se sono tanti: un campo di ricerca e un gruppo chiuso per prefisso, che la ricerca apre. */
export const ToolList: React.FC<{ tools: MCPTool[]; onToolChange: ToolChange }> = ({ tools, onToolChange }) => {
  const [query, setQuery] = useState('');
  // I gruppi che l'utente ha girato rispetto a come stanno: chiusi, aperti mentre si cerca
  const [flipped, setFlipped] = useState<ReadonlySet<string>>(new Set());
  const long = tools.length > LONG;
  const words = long ? query.toLowerCase().split(/\s+/).filter(Boolean) : [];
  const searching = words.length > 0;
  const found = tools.filter((tool) => matches(tool, words));
  const grouped = long && tools.some(groupOf);
  // In ordine alfabetico, e in fondo quelli senza prefisso
  const groups = [...new Set(found.map(groupOf))].sort((a, b) => Number(!a) - Number(!b) || a.localeCompare(b));

  const search = (value: string) => {
    setQuery(value);
    setFlipped(new Set());
  };
  const flip = (group: string) =>
    setFlipped((before) => {
      const next = new Set(before);
      if (!next.delete(group)) next.add(group);
      return next;
    });
  const rows = (list: MCPTool[], group = '') =>
    list.map((tool) => (
      <ToolRow key={tool.name} tool={tool} name={group ? shortName(tool).slice(group.length + 2) : shortName(tool)} onToolChange={onToolChange} />
    ));

  return (
    <div className="border-t border-border/60">
      {long && (
        <div className="px-3 py-1.5">
          <input
            type="search"
            value={query}
            onChange={(e) => search(e.target.value)}
            placeholder="Cerca per nome o descrizione"
            aria-label="Cerca tra i tool"
            className={touchFieldClass}
          />
        </div>
      )}
      <div className="stack-divide-y stack-divide-border/40 max-h-[60vh] overflow-y-auto custom-scrollbar">
        {!grouped && rows(found)}
        {grouped &&
          groups.map((group) => {
            const members = found.filter((tool) => groupOf(tool) === group);
            const total = tools.filter((tool) => groupOf(tool) === group).length;
            const open = searching !== flipped.has(group);
            return (
              <div key={group}>
                <button
                  type="button"
                  onClick={() => flip(group)}
                  aria-expanded={open}
                  className="w-full min-h-10 px-3 flex items-center gap-1.5 text-xs text-fg hover:bg-panel-hover cursor-pointer"
                >
                  {open ? <ChevronDown size={12} aria-hidden /> : <ChevronRight size={12} aria-hidden />}
                  <span className="font-mono break-all">{group || 'altri'}</span>
                  <span className="text-fg-muted">({searching ? `${members.length} di ${total}` : total})</span>
                </button>
                {open && <div className="stack-divide-y stack-divide-border/40 border-t border-border/40 pl-2">{rows(members, group)}</div>}
              </div>
            );
          })}
        {found.length === 0 && (
          <p role="status" className="px-3 py-2 text-xs text-fg-muted">
            Nessun tool corrisponde.
          </p>
        )}
      </div>
    </div>
  );
};
