"""Punto unico verso i server MCP: un client per server, catalogo aggregato e instradamento delle chiamate.

Il catalogo è in cache per `CACHE_TTL_SECONDS` e si ricarica subito (`invalidate`) quando cambiano server
o impostazioni dei tool, senza riavviare il backend. Se un server non risponde, restano i suoi ultimi tool noti.
"""
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Dict, List, Optional, Tuple

from app.mcp import store
from app.mcp.client import MCPClient
from app.mcp.store import MCPServer

logger = logging.getLogger("mcp_hub")

CACHE_TTL_SECONDS = 120


@dataclass
class ServerStatus:
    ok: bool = False
    tool_count: int = 0
    error: Optional[str] = None
    checked_at: Optional[float] = None


@dataclass
class _Discovery:
    """Tool di un server come li espone il server stesso: [{name, description, inputSchema, annotations}]."""
    tools: List[Dict[str, Any]] = field(default_factory=list)
    status: ServerStatus = field(default_factory=ServerStatus)


class MCPHub:
    def __init__(self):
        self._lock = threading.Lock()  # stato condiviso: client, discovery, route
        self._refresh_lock = threading.Lock()  # una sola ricarica alla volta; la rete gira fuori da `_lock`
        self._clients: Dict[str, Tuple[Tuple[str, str], MCPClient]] = {}
        self._discoveries: Dict[str, _Discovery] = {}
        self._routes: Dict[str, Tuple[str, str]] = {}  # nome nel catalogo -> (server, nome remoto)
        self._loaded_at = 0.0
        # Sale a ogni `invalidate`: una ricarica partita prima non scrive il catalogo di un server che non c'è più
        self._generation = 0

    # --- server e client -----------------------------------------------------------

    def servers(self) -> List[MCPServer]:
        """Server predefinito (se ha un indirizzo) seguito da quelli registrati dalla UI."""
        builtin = store.builtin_server()
        return [*([builtin] if builtin else []), *store.list_servers()]

    def _client(self, server: MCPServer) -> MCPClient:
        key = (server.url, server.token)
        with self._lock:
            cached = self._clients.get(server.id)
            if cached and cached[0] == key:
                return cached[1]
            if cached:
                self._close_later(cached[1])
            client = MCPClient(server.url, api_key=server.token)
            self._clients[server.id] = (key, client)
            return client

    def invalidate(self, server_id: Optional[str] = None) -> None:
        """Forza la ricarica del catalogo; con `server_id` chiude anche il client di quel server."""
        with self._lock:
            self._loaded_at = 0.0
            self._generation += 1
            if server_id is not None:
                cached = self._clients.pop(server_id, None)
                self._discoveries.pop(server_id, None)
                self._routes = {name: route for name, route in self._routes.items() if route[0] != server_id}
            else:
                cached = None
        if cached:
            self._close_later(cached[1])

    @staticmethod
    def _close_later(client: MCPClient) -> None:
        """`close` aspetta la chiamata in corso sul client (fino a minuti): chi cambia un server non la aspetta."""
        threading.Thread(target=client.close, name="mcp-client-close", daemon=True).start()

    # --- discovery -----------------------------------------------------------------

    def _discover(self, server: MCPServer) -> _Discovery:
        previous = self._discoveries.get(server.id, _Discovery())
        try:
            tools = self._client(server).list_tools()
            return _Discovery(tools, ServerStatus(ok=True, tool_count=len(tools), checked_at=time.time()))
        except Exception as e:
            logger.warning(f"Discovery del server MCP '{server.id}' fallita: {e}")
            return _Discovery(previous.tools, ServerStatus(ok=False, tool_count=len(previous.tools), error=str(e), checked_at=time.time()))

    def _is_fresh(self) -> bool:
        return time.time() - self._loaded_at < CACHE_TTL_SECONDS

    def refresh(self, force: bool = False) -> None:
        """Interroga in parallelo i server attivi se la cache è scaduta (o con `force`)."""
        if not force and self._is_fresh():
            return
        with self._refresh_lock:
            # Un'altra richiesta può aver appena ricaricato mentre questa aspettava
            if not force and self._is_fresh():
                return
            while True:
                generation = self._generation
                servers = [s for s in self.servers() if s.enabled]
                with ThreadPoolExecutor(max_workers=max(1, len(servers))) as pool:
                    results = dict(zip([s.id for s in servers], pool.map(self._discover, servers), strict=True))

                routes: Dict[str, Tuple[str, str]] = {}
                for server in servers:
                    for tool in results[server.id].tools:
                        name = server.tool_name(tool["name"])
                        if name in routes:
                            logger.warning(f"Tool '{name}' esposto da più server: resta quello di '{routes[name][0]}'")
                            continue
                        routes[name] = (server.id, tool["name"])
                with self._lock:
                    if generation != self._generation:
                        continue  # un server è cambiato mentre lo si interrogava: si ricarica
                    self._discoveries = results
                    self._routes = routes
                    self._loaded_at = time.time()
                    return

    def tools(self, include_disabled: bool = False, force: bool = False) -> List[Dict[str, Any]]:
        """Catalogo: [{name, description, parameters, server, enabled, risk, annotations}]; senza `include_disabled` solo
        i tool attivi. `annotations`: i suggerimenti dichiarati dal server (`readOnlyHint`, ...), {} se nessuno."""
        self.refresh(force)
        settings = store.tool_settings()
        with self._lock:
            catalog = []
            for name, (server_id, remote) in self._routes.items():
                tool = next(t for t in self._discoveries[server_id].tools if t["name"] == remote)
                setting = settings.get(name, store.ToolSetting())
                if setting.enabled or include_disabled:
                    catalog.append(
                        {
                            "name": name,
                            "description": tool["description"],
                            "parameters": tool["inputSchema"],
                            "server": server_id,
                            "enabled": setting.enabled,
                            "risk": setting.risk,
                            "annotations": dict(tool.get("annotations") or {}),
                        }
                    )
            return catalog

    def annotations(self, tool_name: str) -> Dict[str, bool]:
        """I suggerimenti dichiarati dal server per un tool del catalogo, dall'ultimo elenco letto: non interroga i
        server (chi esegue un tool ha appena letto il catalogo). {} per un tool sconosciuto o senza suggerimenti."""
        with self._lock:
            route = self._routes.get(tool_name)
            if route is None:
                return {}
            discovery = self._discoveries.get(route[0])
            tool = next((t for t in discovery.tools if t["name"] == route[1]), None) if discovery else None
            return dict((tool or {}).get("annotations") or {})

    def status(self) -> Dict[str, ServerStatus]:
        with self._lock:
            return {sid: d.status for sid, d in self._discoveries.items()}

    def test(self, server: MCPServer) -> Dict[str, Any]:
        """Prova di connessione con un client usa e getta (anche per un server non ancora salvato)."""
        client = MCPClient(server.url, api_key=server.token)
        start = time.monotonic()
        try:
            tools = client.list_tools()
            return {"ok": True, "tool_count": len(tools), "tools": [t["name"] for t in tools],
                    "latency_ms": int((time.monotonic() - start) * 1000)}
        except Exception as e:
            return {"ok": False, "error": str(e), "latency_ms": int((time.monotonic() - start) * 1000)}
        finally:
            client.close()

    # --- esecuzione ------------------------------------------------------------------

    def call_tool(self, tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Esegue un tool del catalogo sul suo server. Un tool disattivato non è eseguibile."""
        route = self._routes.get(tool_name)
        if route is None:
            self.refresh(force=True)
            route = self._routes.get(tool_name)
        if route is None:
            return {"error": f"Tool MCP '{tool_name}' non trovato in nessun server attivo."}
        if not store.tool_setting(tool_name).enabled:
            return {"error": f"Il tool MCP '{tool_name}' è disattivato."}
        server_id, remote = route
        server = store.get_server(server_id)
        if server is None or not server.enabled:
            return {"error": f"Il server MCP '{server_id}' non è attivo."}
        return self._client(server).call_tool(remote, arguments)


@lru_cache(maxsize=1)
def get_mcp_hub() -> MCPHub:
    return MCPHub()
