"""I connettori che il codice conosce. Uno nuovo si aggiunge a `CONNECTORS`: tool, conferme e tabella non cambiano."""
from typing import Dict, Optional

from app.connectors.base import Connector
from app.connectors.home_assistant import HomeAssistantConnector

CONNECTORS: Dict[str, Connector] = {c.id: c for c in (HomeAssistantConnector(),)}


def same_service(mcp_tool: str) -> bool:
    """Un tool MCP che viene da un servizio che è anche un connettore."""
    return any(c.owns_mcp_tool(mcp_tool) for c in CONNECTORS.values())


def get(connector_id: str) -> Optional[Connector]:
    return CONNECTORS.get(connector_id)
