import React, { useImperativeHandle, useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import { ChevronDown, ChevronUp, Edit2, Loader2, PlugZap, Server, Trash2 } from 'lucide-react';
import type { MCPServer, MCPTool, ToolRisk } from '../../../api/mcp';
import { Toggle } from '../../Toggle';
import { ToolList } from './ToolList';

export interface ToolsHandle {
  /** Apre l'elenco dei tool e porta il focus sulla ricerca (o, se è corto, sulla prima scelta). */
  show: () => void;
}

interface ServerCardProps {
  server: MCPServer;
  tools: MCPTool[];
  onToggle: (enabled: boolean) => void;
  onEdit: () => void;
  onDelete: () => void;
  onTest: () => Promise<void>;
  onToolChange: (tool: MCPTool, change: { enabled: boolean; risk: ToolRisk }) => void;
  toolsRef?: React.Ref<ToolsHandle>;
  /** I campi del server predefinito, aperti sotto la sua intestazione. */
  editor?: React.ReactNode;
  editButtonRef?: React.Ref<HTMLButtonElement>;
}

function statusBadge(server: MCPServer) {
  if (!server.url) return { label: 'Nessun indirizzo', className: 'bg-panel-header text-fg-muted border-border' };
  if (!server.enabled) return { label: 'Disattivato', className: 'bg-panel-header text-fg-muted border-border' };
  if (!server.status) return { label: 'Mai contattato', className: 'bg-panel-header text-fg-muted border-border' };
  if (server.status.ok) return { label: `${server.status.tool_count} tool`, className: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30' };
  return { label: 'Non raggiungibile', className: 'bg-rose-500/15 text-rose-300 border-rose-500/30' };
}

export const ServerCard: React.FC<ServerCardProps> = ({ server, tools, onToggle, onEdit, onDelete, onTest, onToolChange, editor, editButtonRef, toolsRef }) => {
  const [isOpen, setIsOpen] = useState(false);
  const listRef = useRef<HTMLDivElement>(null);
  const [isTesting, setIsTesting] = useState(false);
  const badge = statusBadge(server);
  const disabledCount = tools.filter((t) => !t.enabled).length;

  useImperativeHandle(toolsRef, () => ({
    show: () => {
      flushSync(() => setIsOpen(true));
      listRef.current?.querySelector<HTMLElement>('input[type="search"], select')?.focus();
    },
  }), []);

  const test = async () => {
    setIsTesting(true);
    await onTest();
    setIsTesting(false);
  };

  return (
    <div className="rounded-xl border border-border bg-panel/60">
      <div className="p-3 flex items-start justify-between gap-2">
        <div className="flex items-start gap-2.5 min-w-0">
          <div className="p-1.5 rounded-lg bg-accent/10 border border-accent/20 text-accent-text shrink-0">
            <Server size={14} />
          </div>
          <div className="min-w-0">
            <div className="flex items-center gap-1.5 flex-wrap">
              <span className="text-xs font-semibold text-fg">{server.name}</span>
              <span className="font-mono text-xs text-fg-muted">{server.id}</span>
              {server.builtin && (
                <span className="text-xs uppercase tracking-wider px-1.5 py-0.5 rounded-sm bg-accent/10 text-accent-text border border-accent/30">predefinito</span>
              )}
              <span className={`text-xs px-1.5 py-0.5 rounded-full border ${badge.className}`}>{badge.label}</span>
            </div>
            <p className="font-mono text-xs text-fg-muted truncate" title={server.url}>{server.url}</p>
            {server.enabled && server.status?.error && <p className="text-xs text-rose-400 mt-0.5 line-clamp-2">{server.status.error}</p>}
          </div>
        </div>

        <div className="flex items-center gap-1 shrink-0">
          {server.url && (
            <button type="button" onClick={test} disabled={isTesting} className="p-1.5 rounded-lg text-fg-muted hover:text-accent-text hover:bg-panel-hover cursor-pointer" title="Prova connessione">
              {isTesting ? <Loader2 size={13} className="animate-spin" /> : <PlugZap size={13} />}
            </button>
          )}
          <button
            ref={editButtonRef}
            type="button"
            onClick={onEdit}
            aria-expanded={server.builtin ? Boolean(editor) : undefined}
            className="p-1.5 rounded-lg text-fg-muted hover:text-fg hover:bg-panel-hover cursor-pointer"
            title={server.builtin ? 'Modifica indirizzo e chiave' : 'Modifica server'}
          >
            <Edit2 size={13} />
          </button>
          {!server.builtin && (
            <>
              <button type="button" onClick={onDelete} className="p-1.5 rounded-lg text-fg-muted hover:text-rose-400 hover:bg-panel-hover cursor-pointer" title="Elimina server">
                <Trash2 size={13} />
              </button>
              <Toggle checked={server.enabled} onChange={onToggle} size="sm" activeClass="peer-checked:bg-emerald-500" title={server.enabled ? 'Disattiva server' : 'Attiva server'} />
            </>
          )}
        </div>
      </div>

      {editor}

      {tools.length > 0 && (
        <>
          <button
            onClick={() => setIsOpen(!isOpen)}
            className="w-full px-3 py-1.5 border-t border-border/60 flex items-center justify-between text-xs text-fg-muted hover:text-fg cursor-pointer"
          >
            <span className="flex items-center gap-1">
              {isOpen ? <ChevronUp size={12} /> : <ChevronDown size={12} />}
              Tool ({tools.length}): conferme e attivazione{disabledCount > 0 && ` · ${disabledCount} disattivati`}
            </span>
          </button>
          {isOpen && (
            <p className="px-3 py-1.5 border-t border-border/60 text-xs text-fg-muted">
              «Libero»: l'agente esegue il tool senza chiedere conferma, salvo con la sicurezza «Safest» o in una chat isolata.
            </p>
          )}
          {isOpen && (
            <div ref={listRef}>
              <ToolList tools={tools} onToolChange={onToolChange} />
            </div>
          )}
        </>
      )}
    </div>
  );
};
