"""I connettori che il codice conosce. Uno nuovo si aggiunge a `CONNECTORS`: tool, conferme e tabella non cambiano."""
from typing import Dict, Optional

from app.connectors.base import Connector
from app.connectors.home_assistant import HomeAssistantConnector

CONNECTORS: Dict[str, Connector] = {c.id: c for c in (HomeAssistantConnector(),)}


def get(connector_id: str) -> Optional[Connector]:
    return CONNECTORS.get(connector_id)
