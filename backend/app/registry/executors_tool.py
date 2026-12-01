"""Registry degli esecutori esterni (docs/tasks/T5A_CONTRACT.md, punto 5.2).

- `start_external_task`: affida un lavoro di codice a Claude Code, agy o Grok sul repository di un runner. Crea un task
  esterno (stessa validazione della Web UI) e risponde subito: l'esito arriva nella conversazione. Il brief è un'uscita di
  dati verso la CLI: il controllo delle uscite del registry (`flows`, destinazione `executor:<cli>`) vale come per ogni tool.

Tool interno, non esposto al modello: `external_delete_branch` elimina il ramo del job sul runner (lo usa solo il ritorno
indietro dei task, T3_CONTRACT); un ramo già sparito conta come annullato. Pubblicare un ramo NON è un tool: lo fa solo
l'utente dalla Web UI (T5B_CONTRACT).
"""
import logging
from typing import Any, Dict, List

from app.executors import client, service
from app.executors.config import CLI_NAMES, CLIS
from app.registry.base import BaseToolRegistry

logger = logging.getLogger("registry.executors")

START = "start_external_task"
DELETE_BRANCH = "external_delete_branch"


class ExecutorsRegistry(BaseToolRegistry):
    @property
    def name(self) -> str:
        return "executors"

    def get_tools(self) -> List[Dict[str, Any]]:
        names = ", ".join(f"'{cli}' = {CLI_NAMES[cli]}" for cli in CLIS)
        return [{
            "name": START,
            "description": "Affida un lavoro di programmazione a un agente esterno (Claude Code, agy o Grok) che lavora su un "
                           "repository del workspace, su un ramo suo, e riporta diff e test. Vale per lavori lunghi su "
                           "codice; il tool risponde subito e l'esito arriva nella conversazione. Funziona solo se gli agenti "
                           "esterni sono attivi nelle impostazioni.",
            "parameters": {
                "type": "object",
                "properties": {
                    "cli": {"type": "string", "enum": list(CLIS), "description": f"L'agente: {names}."},
                    "repo": {"type": "string", "description": "Il repository, come percorso relativo alla radice del "
                                                              "workspace (per esempio 'progetti/agent-projects')."},
                    "request": {"type": "string", "description": "Il brief completo, scritto con il contesto della "
                                                                 "conversazione: obiettivo, quando è fatto, file e limiti. "
                                                                 "L'agente non vede la conversazione."},
                    "project": {"type": "string", "description": "Lo slug di un progetto, se il lavoro ne fa parte "
                                                                 "(facoltativo): l'agente ne legge il contesto e il suo "
                                                                 "rapporto resta nella cartella del progetto."},
                },
                "required": ["cli", "repo", "request"],
            },
        }]

    def internal_tools(self) -> List[Dict[str, Any]]:
        return [{
            "name": DELETE_BRANCH,
            "description": "Elimina il ramo di un job dell'esecutore esterno.",
            "parameters": {"type": "object", "properties": {"job_id": {"type": "string"}}, "required": ["job_id"]},
        }]

    def execute_tool(self, tool_name: str, args: Dict[str, Any]) -> Any:
        if tool_name == START:
            return service.start_from_tool(args)
        if tool_name == DELETE_BRANCH:
            return self._delete_branch(args)
        return {"error": f"Tool '{tool_name}' non gestito dal registry executors"}

    @staticmethod
    def _delete_branch(args: Dict[str, Any]) -> Dict[str, Any]:
        job_id = str(args.get("job_id") or "").strip()
        if not job_id:
            return {"error": "Parametro 'job_id' obbligatorio"}
        try:
            answer = client.from_settings().delete_branch(job_id)
        except client.RunnerError as e:
            if e.status == 404:  # il ramo (o il job) non c'è più: era già stato tolto
                return {"status": "not_found", "job_id": job_id}
            return {"error": str(e)}
        # Un ramo pubblicato si elimina anche sul remoto (T5B_CONTRACT): il runner dice com'è andata (`null` se non c'era)
        return {"status": "deleted", "job_id": job_id, "remote_deleted": answer.get("remote_deleted"),
                "remote_error": answer.get("remote_error")}
