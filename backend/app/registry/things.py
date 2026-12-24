"""Registry «things»: le cose del mondo reale collegate all'assistente (docs/home/HOME_DESIGN.md).

Tre tool uguali per ogni connettore. La conferma di un'azione si decide prima, in `connectors.guard`. `ThingsReadRegistry`
("things_read") ha i due tool di lettura: sta nella modalità `ask`. Con la tabella vuota i tool non ci sono.
"""
import logging
from typing import Any, Dict, List

from app.connectors import guard, service, store
from app.connectors.base import ThingError
from app.registry.base import BaseToolRegistry
from app.security.flows import Label

logger = logging.getLogger("connectors")

_ID = {"type": "string", "description": f"L'id della cosa, come lo dà `{guard.LIST}`."}
_DEFINITIONS: List[Dict[str, Any]] = [
    {
        "name": guard.LIST,
        "description": "Le cose del mondo reale che l'utente ti lascia usare (casa, impianti, altri servizi), con id, area, "
                       "stato e azioni possibili. Chiamalo prima degli altri: gli id si prendono da qui. Se due cose hanno "
                       "lo stesso nome le distingue l'area; se non è chiaro quale, chiedi all'utente.",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": guard.READ,
        "description": "Lo stato di adesso di una cosa, con i suoi dettagli (temperatura, posizione...).",
        "parameters": {"type": "object", "properties": {"id": _ID}, "required": ["id"]},
    },
    {
        "name": guard.ACT,
        "description": "Fa un'azione su una cosa, solo se l'utente l'ha chiesta. Se serve una conferma l'utente la riceve da "
                       "sé sullo schermo: non chiederla tu. Riferisci lo stato che il risultato riporta (`done`: true fatto, "
                       "false non risulta fatto, null non si sa).",
        "parameters": {"type": "object", "properties": {
            "id": _ID,
            "action": {"type": "string", "description": f"L'id di una delle azioni che `{guard.LIST}` dà per quella cosa."},
            "value": {"type": ["number", "string"], "description": "Il valore, solo per le azioni che lo vogliono."},
        }, "required": ["id", "action"]},
    },
]


class ThingsReadRegistry(BaseToolRegistry):
    _tools = (guard.LIST, guard.READ)

    @property
    def name(self) -> str:
        return "things_read"

    def get_tools(self) -> List[Dict[str, Any]]:
        return [d for d in _DEFINITIONS if d["name"] in self._tools] if store.entries() else []

    def execute_tool(self, tool_name: str, args: Dict[str, Any]) -> Any:
        """Ogni risultato porta la sua etichetta (`data_label`, letta da `flows.result_tag`)."""
        label = Label.INTERNAL
        try:
            if tool_name == guard.LIST:
                result = service.list_things()
            elif tool_name == guard.READ:
                result, label = service.read_thing(args.get("id"))
            elif tool_name == guard.ACT and tool_name in self._tools:
                result = service.act(args)
            else:
                result = {"error": f"Tool '{tool_name}' non gestito dal registry {self.name}."}
        except ThingError as e:
            result = {"error": str(e)}
        return {**result, "data_label": label.key}


class ThingsRegistry(ThingsReadRegistry):
    _tools = guard.TOOLS

    @property
    def name(self) -> str:
        return "things"
