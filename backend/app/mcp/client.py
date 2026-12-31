"""Client MCP sincrono sull'SDK ufficiale (transport Streamable HTTP).

Il grafo e i registry sono sincroni: un event loop dedicato, in un thread daemon, tiene aperta
una sessione per server (i client sono gestiti da `app.mcp.hub`). La sessione vive dentro un unico task (`_hold_session`),
così trasporto e ClientSession vengono aperti e chiusi nello stesso task come richiede anyio.

Retry con reset di sessione:
- `list_tools` è di sola lettura: dopo un errore resetta la sessione e ritenta una volta.
- `call_tool` ritenta solo se la sessione era già aperta prima della chiamata (tipicamente
  scaduta perché MetaMCP è stato riavviato) e l'errore non è un timeout. Una sessione appena
  creata o un timeout non vengono ritentati: il tool potrebbe essere già stato eseguito.
"""
import asyncio
import json
import logging
import threading
from typing import Any, Dict, List, Optional

import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from app.mcp.images import with_images

logger = logging.getLogger("mcp_client")

CONNECT_TIMEOUT_SECONDS = 15.0
LIST_TIMEOUT_SECONDS = 25.0
CALL_TIMEOUT_SECONDS = 120.0


# Suggerimenti di un tool MCP (specifica 2025-03-26, `ToolAnnotations`): nome nel protocollo -> attributo dell'SDK
_ANNOTATION_FIELDS = {
    "readOnlyHint": "read_only_hint",
    "destructiveHint": "destructive_hint",
    "idempotentHint": "idempotent_hint",
    "openWorldHint": "open_world_hint",
}


def _reason(error: BaseException, api_key: str) -> str:
    """Il motivo di un errore senza la chiave: un server può ripeterla nella risposta, e l'errore arriva alla UI e ai log."""
    while isinstance(error, BaseExceptionGroup) and error.exceptions:
        error = error.exceptions[0]  # "unhandled errors in a TaskGroup" non dice niente
    text = str(error) or type(error).__name__
    if api_key:
        for form in (api_key, api_key.encode("unicode_escape").decode("ascii")):
            text = text.replace(form, "***")
    return text


def tool_annotations(tool: Any) -> Dict[str, bool]:
    """I suggerimenti booleani che il server dichiara per il tool, con i nomi del protocollo; {} se non ne dichiara.
    Accetta l'oggetto dell'SDK (attributi snake_case) e un dict (camelCase, come arriva in JSON)."""
    raw = getattr(tool, "annotations", None)
    if raw is None and isinstance(tool, dict):
        raw = tool.get("annotations")
    if raw is None:
        return {}
    found: Dict[str, bool] = {}
    for name, attr in _ANNOTATION_FIELDS.items():
        value = raw.get(name, raw.get(attr)) if isinstance(raw, dict) else getattr(raw, attr, None)
        if isinstance(value, bool):
            found[name] = value
    return found


class MCPClient:
    def __init__(self, url: str, api_key: str = ""):
        self.url = url
        self._api_key = api_key
        self.headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._lock = threading.Lock()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._session: Optional[ClientSession] = None
        self._close_event: Optional[asyncio.Event] = None
        self._holder: Optional[asyncio.Task] = None

    # --- event loop e sessione ------------------------------------------------

    def _ensure_loop(self) -> asyncio.AbstractEventLoop:
        if self._loop is None:
            self._loop = asyncio.new_event_loop()
            threading.Thread(target=self._loop.run_forever, name="mcp-client-loop", daemon=True).start()
        return self._loop

    def _run(self, coro, timeout: float):
        return asyncio.run_coroutine_threadsafe(coro, self._ensure_loop()).result(timeout=timeout)

    async def _hold_session(self, ready: asyncio.Future, close: asyncio.Event):
        try:
            timeout = httpx2.Timeout(CONNECT_TIMEOUT_SECONDS, read=CALL_TIMEOUT_SECONDS)
            async with httpx2.AsyncClient(headers=self.headers, timeout=timeout) as http_client:
                async with streamable_http_client(self.url, http_client=http_client) as streams:
                    async with ClientSession(streams[0], streams[1]) as session:
                        await session.initialize()
                        ready.set_result(session)
                        await close.wait()
        except Exception as e:
            if not ready.done():
                ready.set_exception(e)
            else:
                logger.warning(f"Sessione MCP chiusa con errore: {_reason(e, self._api_key)}")

    async def _open(self):
        ready = asyncio.get_running_loop().create_future()
        close = asyncio.Event()
        holder = asyncio.create_task(self._hold_session(ready, close))
        try:
            session = await asyncio.wait_for(ready, CONNECT_TIMEOUT_SECONDS)
        except BaseException:
            holder.cancel()
            raise
        return session, close, holder

    async def _close(self, close: asyncio.Event, holder: asyncio.Task):
        close.set()
        try:
            await asyncio.wait_for(holder, 5)
        except Exception:
            holder.cancel()

    def _session_alive(self) -> bool:
        return self._session is not None and self._holder is not None and not self._holder.done()

    def _connect(self) -> ClientSession:
        if not self._session_alive():
            self._reset()
            self._session, self._close_event, self._holder = self._run(self._open(), CONNECT_TIMEOUT_SECONDS + 5)
            logger.info(f"Sessione MCP aperta su {self.url}")
        return self._session

    def _reset(self):
        if self._close_event is not None and self._holder is not None:
            try:
                self._run(self._close(self._close_event, self._holder), 10)
            except Exception as e:
                logger.debug(f"Chiusura sessione MCP: {_reason(e, self._api_key)}")
        self._session = self._close_event = self._holder = None

    def close(self) -> None:
        """Chiude la sessione e ferma l'event loop del client (server rimosso o riconfigurato)."""
        with self._lock:
            self._reset()
            if self._loop is not None:
                self._loop.call_soon_threadsafe(self._loop.stop)
                self._loop = None

    # --- API ------------------------------------------------------------------

    def list_tools(self) -> List[Dict[str, Any]]:
        """Tool esposti dal server: [{name, description, inputSchema, annotations}]. `annotations` sono i suggerimenti
        del server sul comportamento del tool (`readOnlyHint`, `destructiveHint`, ...), solo quelli dichiarati."""
        with self._lock:
            for attempt in (1, 2):
                try:
                    session = self._connect()
                    result = self._run(session.list_tools(), LIST_TIMEOUT_SECONDS)
                    return [
                        {
                            "name": t.name,
                            "description": t.description or "",
                            "inputSchema": t.input_schema or {"type": "object", "properties": {}},
                            "annotations": tool_annotations(t),
                        }
                        for t in result.tools
                    ]
                except Exception as e:
                    self._reset()
                    reason = _reason(e, self._api_key)
                    if attempt == 2:
                        raise RuntimeError(f"MCP list_tools fallito: {reason}") from None
                    logger.warning(f"MCP list_tools fallito ({reason}): nuova sessione e nuovo tentativo")
        raise AssertionError("unreachable")

    def call_tool(self, tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Esegue un tool. Errore del tool → {"error": testo}; JSON oggetto → dict; altro testo → {"content": testo}.
        Le immagini della risposta stanno a parte (app.mcp.images)."""
        with self._lock:
            for attempt in (1, 2):
                reused = self._session_alive()
                try:
                    session = self._connect()
                    result = self._run(session.call_tool(tool_name, arguments=arguments), CALL_TIMEOUT_SECONDS)
                    return _normalize_result(result)
                except Exception as e:
                    self._reset()
                    retry = attempt == 1 and reused and not isinstance(e, TimeoutError)
                    reason = _reason(e, self._api_key)
                    if not retry:
                        raise RuntimeError(f"MCP call_tool('{tool_name}') fallito: {reason}") from None
                    logger.warning(f"MCP call_tool('{tool_name}') fallito su sessione esistente ({reason}): nuova sessione e nuovo tentativo")
        raise AssertionError("unreachable")


def _normalize_result(result: Any) -> Dict[str, Any]:
    blocks = getattr(result, "content", None) or []
    text = "\n".join(item.text for item in blocks if hasattr(item, "text"))
    if getattr(result, "is_error", False):
        return {"error": text or "Il tool MCP ha restituito un errore senza dettagli"}
    return with_images(_value_of(text, getattr(result, "structured_content", None)), blocks)


def _value_of(text: str, structured: Any) -> Dict[str, Any]:
    if text.lstrip().startswith("{"):
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                return parsed
        except ValueError:
            pass
    if isinstance(structured, dict) and not text:
        return structured
    return {"content": text}
