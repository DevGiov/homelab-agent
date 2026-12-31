import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Loader2, Plus, RefreshCw } from 'lucide-react';
import {
  createMcpServer,
  deleteMcpServer,
  listMcpServers,
  listMcpTools,
  reloadMcpServers,
  testMcpServer,
  updateMcpServer,
  updateMcpTool,
  type MCPServer,
  type MCPTool,
} from '../../../api/mcp';
import { useConfirm } from '../../../hooks/useConfirm';
import { useFeedback } from '../../../hooks/useFeedback';
import { formatApiError } from '../../../utils/error';
import { ConfirmDialog } from '../../ConfirmDialog';
import { DefaultServerForm } from './DefaultServerForm';
import { ServerCard, type ToolsHandle } from './ServerCard';
import { ServerForm } from './ServerForm';
import { McpFlowsSection } from './McpFlowsSection';

/** La scheda del server predefinito quando non ha un indirizzo (l'API non lo elenca): da qui lo si rimette. */
const NO_DEFAULT_SERVER: MCPServer = { id: 'metamcp', name: 'MetaMCP', url: '', enabled: false, builtin: true, has_token: false, status: null };

/** Server MCP collegati all'agente e impostazioni dei loro tool; le modifiche valgono subito, senza riavvio. */
export const McpTab: React.FC = () => {
  const [servers, setServers] = useState<MCPServer[]>([]);
  const [tools, setTools] = useState<MCPTool[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [form, setForm] = useState<{ server?: MCPServer } | null>(null);
  const { feedback, notify } = useFeedback();
  const { confirm, dialog } = useConfirm();
  const [isLoaded, setIsLoaded] = useState(false);
  const [editingDefault, setEditingDefault] = useState(false);
  // Sale quando cambia il server predefinito: la classificazione si rilegge, può essere tornata al punto di partenza
  const [defaultVersion, setDefaultVersion] = useState(0);
  const editDefaultRef = useRef<HTMLButtonElement>(null);
  const toolsRef = useRef<ToolsHandle>(null);

  const load = useCallback(
    async (refresh = false) => {
      setIsLoading(true);
      try {
        if (refresh) await reloadMcpServers();
        const [serverList, toolList] = await Promise.all([listMcpServers(), listMcpTools()]);
        setServers(serverList);
        setTools(toolList);
        setIsLoaded(true);
      } catch (err) {
        notify('error', `Server MCP non caricati: ${formatApiError(err)}`);
      } finally {
        setIsLoading(false);
      }
    },
    [notify]
  );

  useEffect(() => {
    load();
  }, [load]);

  const attempt = async (action: () => Promise<unknown>, success: string) => {
    try {
      await action();
      notify('success', success);
      await load();
    } catch (err) {
      notify('error', formatApiError(err));
    }
  };

  const changeTool = async (tool: MCPTool, change: { enabled: boolean; risk: MCPTool['risk'] }) => {
    try {
      const updated = await updateMcpTool(tool.name, change);
      setTools((prev) => prev.map((t) => (t.name === tool.name ? { ...t, ...updated } : t)));
    } catch (err) {
      notify('error', formatApiError(err));
    }
  };

  const test = async (server: MCPServer) => {
    try {
      const res = await testMcpServer(server.id);
      if (res.ok) notify('success', `${server.name}: connesso in ${res.latency_ms} ms, ${res.tool_count} tool.`);
      else notify('error', `${server.name}: ${res.error}`);
    } catch (err) {
      notify('error', formatApiError(err));
    }
  };

  const closeDefault = () => {
    setEditingDefault(false);
    editDefaultRef.current?.focus();
  };

  const shown = isLoaded && !servers.some((s) => s.builtin) ? [NO_DEFAULT_SERVER, ...servers] : servers;
  const toolsOf = (server: MCPServer) => tools.filter((t) => t.server === server.id);
  // La card che «Apri l'elenco» apre: quella con più tool
  const withMostTools = shown.reduce<MCPServer | undefined>((most, s) => (toolsOf(s).length > (most ? toolsOf(most).length : 0) ? s : most), undefined);

  return (
    <div className="stack-y-3">
      <ConfirmDialog {...dialog} />
      <div className="flex items-start justify-between gap-3">
        <p className="text-xs text-fg-muted leading-relaxed">
          Server MCP collegati all'agente. I tool dei server aggiunti qui prendono il prefisso <code>id__</code>. Rischio di un tool:{' '}
          <strong>Automatico</strong> usa la classificazione per nome, <strong>Lettura</strong> esegue senza conferma, <strong>Libero</strong>{' '}
          esegue senza conferma anche un'azione (non con la sicurezza «Safest» o in una chat isolata), <strong>Conferma</strong> chiede sempre
          approvazione, <strong>Bloccato</strong> non esegue mai.
        </p>
        <button
          onClick={() => load(true)}
          disabled={isLoading}
          className="p-1.5 rounded-lg border border-border text-fg-muted hover:text-fg hover:bg-panel-hover shrink-0 cursor-pointer"
          title="Ricarica i cataloghi di tutti i server"
        >
          <RefreshCw size={13} className={isLoading ? 'animate-spin' : ''} />
        </button>
      </div>

      {feedback && (
        <div
          className={`p-2 rounded-lg text-xs border ${
            feedback.type === 'success' ? 'bg-emerald-950/40 border-emerald-800/60 text-emerald-300' : 'bg-rose-950/40 border-rose-800/60 text-rose-300'
          }`}
        >
          {feedback.text}
        </div>
      )}

      <McpFlowsSection key={defaultVersion} tools={tools} notify={notify} onShowTools={withMostTools && (() => toolsRef.current?.show())} />

      {form ? (
        <ServerForm
          server={form.server}
          onCancel={() => setForm(null)}
          onSubmit={async ({ id, ...input }) => {
            if (form.server) await updateMcpServer(id, input);
            else await createMcpServer({ id, ...input });
            setForm(null);
            notify('success', form.server ? `Server '${input.name}' aggiornato.` : `Server '${input.name}' aggiunto.`);
            await load();
          }}
        />
      ) : (
        <button
          onClick={() => setForm({})}
          className="w-full py-1.5 rounded-xl border border-dashed border-accent/40 text-accent-text hover:bg-accent/10 text-xs flex items-center justify-center gap-1.5 cursor-pointer"
        >
          <Plus size={13} /> Aggiungi server MCP
        </button>
      )}

      {isLoading && shown.length === 0 ? (
        <div className="flex items-center justify-center gap-2 py-6 text-xs text-fg-muted">
          <Loader2 size={14} className="animate-spin text-accent-text" /> Interrogazione dei server…
        </div>
      ) : (
        shown.map((server) => (
          <ServerCard
            key={server.id}
            server={server}
            tools={toolsOf(server)}
            toolsRef={server.id === withMostTools?.id ? toolsRef : undefined}
            onToggle={(enabled) =>
              attempt(
                () => updateMcpServer(server.id, { name: server.name, url: server.url, enabled }),
                `Server '${server.name}' ${enabled ? 'attivato' : 'disattivato'}.`
              )
            }
            onEdit={() => (server.builtin ? setEditingDefault((open) => !open) : setForm({ server }))}
            editButtonRef={server.builtin ? editDefaultRef : undefined}
            editor={
              server.builtin &&
              editingDefault && (
                <DefaultServerForm
                  confirm={confirm}
                  onClose={closeDefault}
                  onSaved={async (next, message) => {
                    closeDefault();
                    setDefaultVersion((v) => v + 1);
                    if (next.status.ok === false) notify('error', `${message} Il server non risponde: ${next.status.error ?? 'nessun dettaglio'}`);
                    else notify('success', message);
                    await load();
                  }}
                />
              )
            }
            onDelete={async () => {
              if (await confirm({ message: `Eliminare il server '${server.name}'? I suoi tool spariranno dal catalogo dell'agente.` })) {
                attempt(() => deleteMcpServer(server.id), `Server '${server.name}' eliminato.`);
              }
            }}
            onTest={() => test(server)}
            onToolChange={changeTool}
          />
        ))
      )}
    </div>
  );
};
