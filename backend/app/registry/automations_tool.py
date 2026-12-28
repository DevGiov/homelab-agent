"""Registry per strumenti di gestione e ispezione delle automazioni.

Fornisce all'agente tool per:
- Elencare e ispezionare i template canonici disponibili (es. Daily Email Briefing, GitHub Issue Repair)
- Elencare e ispezionare le automazioni attualmente registrate nel database
- Installare un'automazione a partire da un template (con eventuale personalizzazione orario cron)
- Creare automazioni custom strutturate
- Eseguire o simulare (dry-run) una specifica automazione
"""

import contextvars
import json
import logging
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.automations.db import artifacts as artifacts_db
from app.automations.db import definitions as definitions_db
from app.automations.models import AutomationDefinition
from app.core.config import settings
from app.core.local_time import localized
from app.registry.base import BaseToolRegistry, current_thread_var

logger = logging.getLogger("registry.automations")

TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "automations" / "templates"


def _template_tokens(value: str) -> set:
    return {t for t in value.lower().replace("-", "_").split("_") if t and t != "tpl"}


def _resolve_template(template_id: str) -> Optional[Dict[str, Any]]:
    """Risolve un id o alias di template in modo deterministico.

    Priorità: id esatto → id normalizzato o nome file → alias i cui token sono tutti
    contenuti in un solo template (es. "tpl_email_briefing" → "tpl-daily-email-briefing").
    Un alias ambiguo non risolve nulla.
    """
    if not template_id or not TEMPLATES_DIR.exists():
        return None

    templates = []
    for f in sorted(TEMPLATES_DIR.glob("*.json")):
        try:
            with open(f, "r", encoding="utf-8") as fp:
                templates.append((f, json.load(fp)))
        except Exception as e:
            logger.warning(f"Errore caricamento template {f}: {e}")

    for _, data in templates:
        if data.get("id") == template_id:
            return data

    normalized = template_id.lower().replace("-", "_")
    for f, data in templates:
        if str(data.get("id", "")).lower().replace("-", "_") == normalized or f.stem == normalized:
            return data

    wanted = _template_tokens(template_id)
    if not wanted:
        return None
    candidates = [
        data for f, data in templates
        if wanted <= (_template_tokens(str(data.get("id", ""))) | _template_tokens(f.stem))
    ]
    return candidates[0] if len(candidates) == 1 else None



# Tipo del contenuto dall'estensione del file: un gioco .html si scarica e si apre come HTML, non come Markdown
_ARTIFACT_MIME = {".md": "text/markdown", ".markdown": "text/markdown", ".html": "text/html", ".htm": "text/html",
                  ".json": "application/json", ".csv": "text/csv", ".txt": "text/plain", ".svg": "image/svg+xml",
                  ".xml": "application/xml", ".js": "text/javascript", ".css": "text/css", ".py": "text/x-python",
                  ".yaml": "application/yaml", ".yml": "application/yaml"}


def artifact_mime_type(file_name: str) -> str:
    """Il MIME type di un artefatto dal nome del file; senza un'estensione nota resta Markdown, il formato dei report."""
    return _ARTIFACT_MIME.get(Path(file_name).suffix.lower(), "text/markdown")

def chat_context() -> Dict[str, Optional[str]]:
    """La conversazione e il task in cui gira il tool (W24): `thread_id` è sempre la conversazione dell'utente, anche
    dentro un task (dove la chiave del thread è `task:<id>`); `task_id` solo se il tool gira dentro un task."""
    key = current_thread_var.get()
    if not key:
        return {"thread_id": None, "task_id": None}
    from app.tasks import manager, store
    if manager.is_task_key(key):
        task_id = key[len(manager.KEY_PREFIX):]
        try:
            task = store.get(task_id)
        except Exception as e:
            logger.warning(f"Task '{task_id}' non leggibile per collegare l'artefatto: {e}")
            task = None
        return {"thread_id": task["thread_id"] if task else None, "task_id": task_id}
    return {"thread_id": key, "task_id": None}


class AutomationRegistry(BaseToolRegistry):
    """Tool Registry per la gestione delle automazioni e dei template."""

    @property
    def name(self) -> str:
        return "automations"

    def get_tools(self) -> List[Dict[str, Any]]:
        return [
            {
                "name": "list_automation_templates",
                "description": (
                    "Elenca i template pre-configurati di automazione disponibili nel sistema "
                    "(es. Daily Email Briefing, GitHub Issue Auto-Repair Loop) con le rispettive descrizioni, "
                    "trigger schedulati, step e strumenti autorizzati."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {},
                },
            },
            {
                "name": "list_automations",
                "description": (
                    "Elenca tutte le automazioni attualmente installate e registrate nel database di homelab-agent, "
                    "con il rispettivo stato (attiva/disabilitata), schedulazione cron e trigger."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "enabled_only": {
                            "type": "boolean",
                            "description": "Se True, restituisce solo le automazioni abilitate.",
                            "default": False,
                        }
                    },
                },
            },
            {
                "name": "get_automation_details",
                "description": (
                    "Recupera la definizione completa di un'automazione specifica tramite il suo ID "
                    "(o di un template se non ancora installata), inclusi gli step di workflow e le policy di sicurezza."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "automation_id": {
                            "type": "string",
                            "description": "L'ID dell'automazione o del template (es. 'tpl-daily-email-briefing').",
                        }
                    },
                    "required": ["automation_id"],
                },
            },
            {
                "name": "create_automation_from_template",
                "description": (
                    "Installa e attiva un'automazione nel sistema a partire da un template esistente. "
                    "Consente di personalizzare il nome e l'orario di schedulazione cron (es. '0 8 * * 1-5' per le 08:00 dal lunedì al venerdì)."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "template_id": {
                            "type": "string",
                            "description": "ID del template sorgente (es. 'tpl-daily-email-briefing' o 'tpl-github-issue-repair').",
                        },
                        "custom_name": {
                            "type": "string",
                            "description": "Nome personalizzato opzionale per l'automazione.",
                        },
                        "custom_cron": {
                            "type": "string",
                            "description": "Espressione cron opzionale per ridefinire la frequenza di esecuzione (es. '0 9 * * *').",
                        },
                        "enabled": {
                            "type": "boolean",
                            "description": "Se attivare immediatamente l'automazione dopo la creazione.",
                            "default": True,
                        },
                    },
                    "required": ["template_id"],
                },
            },
            {
                "name": "create_custom_automation",
                "description": (
                    "Crea e registra nel database un'automazione completamente personalizzata con trigger, step di workflow "
                    "(azioni deterministiche o task agentici) e policy di sicurezza."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "automation_def": {
                            "type": "object",
                            "description": (
                                "Oggetto JSON conforme ad AutomationDefinition. Campi: id (univoco), name (titolo), "
                                "description (spiegazione), triggers (array trigger), workflow (oggetto con initial_step_id e steps), "
                                "permission_policy (oggetto con allowed_tools e security_mode), budget (guardrail risorse)."
                            ),
                            "properties": {
                                "id": {"type": "string", "description": "ID univoco in snake_case (es. 'auto_github_trending')"},
                                "name": {"type": "string", "description": "Nome descrittivo dell'automazione"},
                                "description": {"type": "string", "description": "Descrizione chiara del task"},
                                "triggers": {
                                    "type": "array",
                                    "description": "Lista dei trigger di avvio. Per esecuzioni pianificate includere un oggetto con type='cron' ed espressione cron a 5 campi (es. '0 12 * * *' per mezzogiorno, '0 10 * * *' per le 10:00, '0 8 * * 1-5' per i giorni feriali alle 08:00).",
                                    "items": {
                                        "type": "object",
                                        "properties": {
                                            "id": {"type": "string", "description": "ID univoco trigger (es. 'trg_cron_1')"},
                                            "type": {"type": "string", "enum": ["cron", "manual"], "description": "'cron' per esecuzione schedulata, 'manual' per avvio ad-hoc"},
                                            "cron_expression": {"type": "string", "description": "Espressione cron standard a 5 campi (es. '0 12 * * *')"},
                                            "timezone": {"type": "string", "default": "Europe/Rome", "description": "Fuso orario (default 'Europe/Rome')"}
                                        },
                                        "required": ["type"]
                                    }
                                },
                                "workflow": {
                                    "type": "object",
                                    "description": "Flusso di esecuzione a step",
                                    "properties": {
                                        "initial_step_id": {"type": "string", "description": "ID del primo step da eseguire (es. 'step_1')"},
                                        "steps": {
                                            "type": "array",
                                            "description": "Lista ordinata degli step",
                                            "items": {
                                                "type": "object",
                                                "properties": {
                                                    "step_id": {"type": "string", "description": "ID univoco step (es. 'step_1_search')"},
                                                    "name": {"type": "string", "description": "Titolo step"},
                                                    "type": {"type": "string", "enum": ["deterministic_action", "agentic_task", "approval_gate"]},
                                                    "action_or_tool": {"type": "string", "description": "Nome tool (es. 'web_search', 'save_artifact', 'http_get')"},
                                                    "parameters": {"type": "object", "description": "Argomenti del tool (es. {'query': '...'})"},
                                                    "prompt_template": {"type": "string", "description": "Prompt per step agentici"}
                                                },
                                                "required": ["step_id", "type"]
                                            }
                                        }
                                    },
                                    "required": ["initial_step_id", "steps"]
                                },
                                "permission_policy": {
                                    "type": "object",
                                    "description": "Policy di sicurezza e tool consentiti",
                                    "properties": {
                                        "allowed_tools": {"type": "array", "items": {"type": "string"}},
                                        "security_mode": {"type": "string", "enum": ["safest", "normal", "auto", "dangerous"], "default": "auto"}
                                    }
                                },
                                "budget": {
                                    "type": "object",
                                    "description": "Guardrail di risorse e sicurezza per la run (opzionale, default sicuri se omesso)",
                                    "properties": {
                                        "max_duration_seconds": {"type": "integer", "default": 300, "description": "Timeout globale run in secondi"},
                                        "max_tokens": {"type": "integer", "default": 50000, "description": "Tetto token consumabili per run"},
                                        "max_llm_calls": {"type": "integer", "default": 10, "description": "Numero max chiamate LLM"},
                                        "max_tool_calls": {"type": "integer", "default": 25, "description": "Numero max tool invocabili"},
                                        "max_retries_per_step": {"type": "integer", "default": 2, "description": "Tentativi retry per step fallito"}
                                    }
                                }
                            },
                            "required": ["name", "workflow"]
                        }
                    },
                    "required": ["automation_def"],
                },
            },
            {
                "name": "update_automation",
                "description": (
                    "Aggiorna o modifica un'automazione esistente (es. per modificare i prompt degli step, "
                    "aggiungere/rimuovere step, modificare orari cron, parametri o budget). "
                    "Non crea duplicati ma aggiorna la definizione esistente."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "automation_id": {
                            "type": "string",
                            "description": "ID dell'automazione da modificare (es. 'auto_github_trending').",
                        },
                        "updates": {
                            "type": "object",
                            "description": (
                                "Campi da aggiornare nella definizione (es. name, description, workflow, "
                                "triggers, budget, permission_policy, enabled, retention_days)."
                            ),
                        },
                    },
                    "required": ["automation_id", "updates"],
                },
            },
            {
                "name": "trigger_automation_run",
                "description": (
                    "Avvia un'esecuzione di un'automazione registrata, in background: restituisce subito il run_id "
                    "(l'esito si vede nella vista Automazioni). "
                    "Supporta la modalità dry_run per testare il flusso in anteprima sicura senza side effect."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "automation_id": {
                            "type": "string",
                            "description": "ID dell'automazione da eseguire.",
                        },
                        "dry_run": {
                            "type": "boolean",
                            "description": "Se True, esegue una simulazione sicura senza modificare dati esterni.",
                            "default": False,
                        },
                    },
                    "required": ["automation_id"],
                },
            },
            {
                "name": "save_artifact",
                "description": (
                    "Salva un file generato (pagina HTML, Markdown, JSON, CSV, SVG, testo) tra gli artefatti. Dalla chat l'utente lo "
                    "vede come scheda sotto la risposta, con anteprima e download: non indicargli percorsi di file. "
                    "L'estensione di 'path' sceglie il tipo (es. gioco.html)."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "title": {
                            "type": "string",
                            "description": "Titolo dell'artefatto o del report."
                        },
                        "content": {
                            "type": "string",
                            "description": "Testo o markdown del contenuto da archiviare."
                        },
                        "content_source": {
                            "type": "string",
                            "description": "Sorgente o riferimento alternativo per il contenuto."
                        },
                        "path": {
                            "type": "string",
                            "description": "Nome del file con l'estensione (es. gioco.html); è solo un nome, non una cartella."
                        },
                        "type": {
                            "type": "string",
                            "description": "Tipo dell'artefatto (default 'report').",
                            "default": "report"
                        }
                    },
                    "required": ["title"]
                },
            },
        ]

    def execute_tool(self, tool_name: str, args: Dict[str, Any]) -> Any:
        if tool_name == "list_automation_templates":
            return self._list_templates()
        elif tool_name == "list_automations":
            enabled_only = args.get("enabled_only", False)
            return localized(self._list_automations(enabled_only=enabled_only))
        elif tool_name == "get_automation_details":
            return localized(self._get_details(args.get("automation_id", "")))
        elif tool_name == "create_automation_from_template":
            return self._create_from_template(
                template_id=args.get("template_id", ""),
                custom_name=args.get("custom_name"),
                custom_cron=args.get("custom_cron"),
                enabled=args.get("enabled", True),
            )
        elif tool_name == "create_custom_automation":
            return self._create_custom(args.get("automation_def", {}))
        elif tool_name == "update_automation":
            return self._update_automation(args.get("automation_id", ""), args.get("updates", {}))
        elif tool_name == "trigger_automation_run":
            return self._trigger_run(
                automation_id=args.get("automation_id", ""),
                dry_run=args.get("dry_run", False),
            )
        elif tool_name in ("save_artifact", "save_report", "file_write", "write_file", "save_file"):
            return self._save_artifact(args)
        else:
            return {"error": f"Tool '{tool_name}' non gestito dal registry 'automations'."}

    def _save_artifact(self, args: Dict[str, Any]) -> Dict[str, Any]:
        import uuid
        from datetime import datetime, timezone
        from pathlib import Path
        title = args.get("title") or args.get("name") or "Report Automazione"
        content = args.get("content") or args.get("content_source") or args.get("body") or ""
        art_type = args.get("type", "report")
        target_path = args.get("path") or args.get("filename") or args.get("target_path") or args.get("storage_uri")
        step_run_id = args.get("step_run_id") or args.get("_step_run_id")
        # Un passo di automazione porta la sua run; senza, l'artefatto nasce in una chat o in un task (W24)
        automation_run = args.get("run_id") or args.get("_run_id")
        run_id = automation_run or artifacts_db.DIRECT_RUN_ID
        context = {"thread_id": None, "task_id": None} if automation_run else chat_context()

        art_id = f"art_{uuid.uuid4().hex[:10]}"
        now_str = datetime.now(timezone.utc).isoformat()

        # Il nome suggerito dal modello resta confinato nella directory degli artefatti, con l'id davanti: due artefatti
        # con lo stesso nome (due chat che salvano "gioco.html") non si sovrascrivono
        file_name = f"{art_id}_{Path(target_path).name}" if target_path and Path(target_path).name else f"{art_id}.md"
        storage_uri = str(Path(settings.artifacts_dir) / file_name)
        mime_type = artifact_mime_type(file_name)
        try:
            p = Path(storage_uri)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(str(content), encoding="utf-8")
        except Exception as e:
            logger.warning(f"Impossibile salvare artefatto su file ({storage_uri}): {e}")
            storage_uri = f"db://artifacts/{art_id}"

        try:
            artifacts_db.save_artifact({
                "artifact_id": art_id,
                "run_id": run_id,
                "step_run_id": step_run_id,
                "name": title,
                "type": art_type,
                "mime_type": mime_type,
                "storage_uri": storage_uri,
                "created_at": now_str,
                **context,
            }, db_path=settings.automations_db_path)
        except Exception as ex:
            logger.warning(f"Errore salvataggio metadati artefatto su DB: {ex}")

        if automation_run:
            return {
                "artifact_id": art_id,
                "run_id": run_id,
                "title": title,
                "content": str(content),
                "storage_uri": storage_uri,
                "mime_type": mime_type,
                "status": "saved",
                "message": f"Artefatto '{title}' salvato con successo."
            }
        # Al modello: l'id e come lo vede l'utente, niente percorso del server (che l'utente non può aprire) né il testo
        return {
            "artifact_id": art_id,
            "title": title,
            "type": art_type,
            "mime_type": mime_type,
            "size": len(str(content).encode("utf-8")),
            "status": "saved",
            "message": (f"Artefatto '{title}' salvato. L'utente lo vede come scheda sotto la tua risposta, con anteprima e "
                        "pulsante di download: rimanda alla scheda, non a un percorso di file."),
        }

    def _list_templates(self) -> List[Dict[str, Any]]:
        templates = []
        if TEMPLATES_DIR.exists():
            for f in sorted(TEMPLATES_DIR.glob("*.json")):
                try:
                    with open(f, "r", encoding="utf-8") as fp:
                        data = json.load(fp)
                        templates.append({
                            "id": data.get("id"),
                            "template_id": data.get("id"),
                            "name": data.get("name"),
                            "description": data.get("description"),
                            "triggers": [
                                {
                                    "type": t.get("type"),
                                    "cron_expression": t.get("cron_expression"),
                                    "timezone": t.get("timezone", "Europe/Rome"),
                                }
                                for t in data.get("triggers", [])
                            ],
                            "steps_count": len(data.get("workflow", {}).get("steps", [])),
                            "steps_summary": [
                                s.get("name") or s.get("step_id")
                                for s in data.get("workflow", {}).get("steps", [])
                            ],
                            "allowed_tools": data.get("permission_policy", {}).get("allowed_tools", []),
                        })
                except Exception as e:
                    logger.warning(f"Errore caricamento template {f}: {e}")
        return templates

    def _list_automations(self, enabled_only: bool = False) -> List[Dict[str, Any]]:
        autos = definitions_db.list_definitions(enabled_only=enabled_only, db_path=settings.automations_db_path)
        result = []
        for a in autos:
            triggers_summary = []
            for t in a.get("triggers", []):
                triggers_summary.append(
                    f"{t.get('type')}" + (f": {t.get('cron_expression')}" if t.get("cron_expression") else "")
                )
            result.append({
                "id": a.get("id"),
                "name": a.get("name"),
                "description": a.get("description"),
                "enabled": a.get("enabled"),
                "version": a.get("version"),
                "triggers": triggers_summary,
                "created_at": a.get("created_at"),
            })
        return result

    def _get_details(self, automation_id: str) -> Dict[str, Any]:
        if not automation_id:
            return {"error": "automation_id obbligatorio."}

        auto = definitions_db.get_definition(automation_id, db_path=settings.automations_db_path)
        if auto:
            return auto

        # Se non trovata nelle attive, cerca nei template
        tpl = _resolve_template(automation_id)
        if tpl:
            tpl["_is_template"] = True
            return tpl

        return {"error": f"Automazione o template '{automation_id}' non trovata."}

    def _create_from_template(
        self,
        template_id: str,
        custom_name: Optional[str] = None,
        custom_cron: Optional[str] = None,
        enabled: bool = True,
    ) -> Dict[str, Any]:
        data = _resolve_template(template_id)
        if not data:
            return {"error": f"Template '{template_id}' non trovato."}

        if custom_name:
            data["name"] = custom_name
        data["enabled"] = enabled
        # Creata dal modello: il revisore della modalità auto non la tratta come scritta dall'utente (W15, B2)
        data["created_by"], data["source_type"] = "agent", "agent"

        # Assegna un ID operativo univoco distinto dal template
        base_id = data.get("id", "auto").replace("tpl-", "auto-").replace("tpl_", "auto_")
        candidate_id = base_id
        if definitions_db.get_definition(candidate_id, db_path=settings.automations_db_path):
            import uuid
            candidate_id = f"{base_id}_{uuid.uuid4().hex[:6]}"
        data["id"] = candidate_id

        if custom_cron:
            for trg in data.get("triggers", []):
                if trg.get("type") == "cron":
                    trg["cron_expression"] = custom_cron

        try:
            auto_def = AutomationDefinition(**data)
            saved = definitions_db.save_definition(auto_def.model_dump(mode="json"), db_path=settings.automations_db_path)

            # Sincronizza lo scheduler in background
            try:
                from app.automations.scheduler import get_scheduler
                sched = get_scheduler()
                sched.sync_triggers()
            except Exception as e:
                logger.warning(f"Sincronizzazione scheduler dopo creazione template non riuscita: {e}")

            return {
                "status": "created",
                "automation_id": saved.get("id"),
                "name": saved.get("name"),
                "enabled": saved.get("enabled"),
                "message": f"Automazione '{saved.get('name')}' creata e attivata con successo!",
            }
        except Exception as e:
            return {"error": f"Errore validazione automazione: {str(e)}"}

    def _create_custom(self, automation_def: Dict[str, Any]) -> Dict[str, Any]:
        if not automation_def or not isinstance(automation_def, dict):
            return {"error": "automation_def deve essere un oggetto JSON valido."}

        try:
            # Preprocessing difensivo: ripulisce chiavi con valore None o stringhe vuote non desiderate
            sanitized_def = {k: v for k, v in automation_def.items() if v is not None}
            # Scritta dal modello, qualunque cosa dica il payload (W15, B2)
            sanitized_def["created_by"], sanitized_def["source_type"] = "agent", "agent"
            auto_obj = AutomationDefinition(**sanitized_def)

            # Pre-flight Validation
            step_ids = [s.step_id for s in auto_obj.workflow.steps]
            if not step_ids:
                return {"error": "Il workflow deve contenere almeno uno step."}
            if auto_obj.workflow.initial_step_id not in step_ids:
                return {
                    "error": (
                        f"initial_step_id '{auto_obj.workflow.initial_step_id}' non corrisponde a nessuno "
                        f"degli step definiti ({step_ids}). Correggi initial_step_id in modo che coincida "
                        f"con il primo step."
                    )
                }

            # Validazione parametri minimi per tool comuni
            for s in auto_obj.workflow.steps:
                if s.action_or_tool == "web_search" and "query" not in s.parameters:
                    return {
                        "error": (
                            f"Nello step '{s.step_id}', il tool 'web_search' richiede il parametro 'query' "
                            f"all'interno di 'parameters': {{'query': '...'}}. Parametri attuali: {s.parameters}"
                        )
                    }

            saved = definitions_db.save_definition(auto_obj.model_dump(mode="json"), db_path=settings.automations_db_path)

            try:
                from app.automations.scheduler import get_scheduler
                sched = get_scheduler()
                sched.sync_triggers()
            except Exception as e:
                logger.warning(f"Sincronizzazione scheduler dopo creazione custom non riuscita: {e}")

            return {
                "status": "created",
                "automation_id": saved.get("id"),
                "name": saved.get("name"),
                "enabled": saved.get("enabled"),
                "message": f"Automazione personalizzata '{saved.get('name')}' registrata con successo!",
            }
        except Exception as e:
            return {"error": f"Errore durante la creazione dell'automazione custom: {str(e)}"}

    def _update_automation(self, automation_id: str, updates: Dict[str, Any]) -> Dict[str, Any]:
        if not automation_id:
            return {"error": "automation_id obbligatorio."}
        if not updates or not isinstance(updates, dict):
            return {"error": "updates deve essere un oggetto JSON con i campi da aggiornare."}

        existing = definitions_db.get_definition(automation_id, db_path=settings.automations_db_path)
        if not existing:
            return {"error": f"Automazione '{automation_id}' non trovata."}

        try:
            merged = dict(existing)
            for k, v in updates.items():
                if v is not None:
                    if k in ("workflow", "budget", "permission_policy", "parameters", "settings") and isinstance(v, dict) and isinstance(merged.get(k), dict):
                        merged[k] = {**merged[k], **v}
                    else:
                        merged[k] = v

            merged["id"] = automation_id
            merged["version"] = int(existing.get("version", 1)) + 1
            # Modificata dal modello: da qui la definizione non conta più come scritta dall'utente (W15, B2)
            merged["created_by"], merged["source_type"] = "agent", "agent"

            clean_def = {k: v for k, v in merged.items() if v is not None}
            auto_obj = AutomationDefinition(**clean_def)

            step_ids = [s.step_id for s in auto_obj.workflow.steps]
            if not step_ids:
                return {"error": "Il workflow deve contenere almeno uno step."}
            if auto_obj.workflow.initial_step_id not in step_ids:
                return {
                    "error": (
                        f"initial_step_id '{auto_obj.workflow.initial_step_id}' non corrisponde a nessuno "
                        f"degli step definiti ({step_ids})."
                    )
                }

            saved = definitions_db.save_definition(auto_obj.model_dump(mode="json"), db_path=settings.automations_db_path)

            try:
                from app.automations.scheduler import get_scheduler
                sched = get_scheduler()
                if sched.is_running:
                    sched.sync_triggers()
            except Exception as e:
                logger.warning(f"Sincronizzazione scheduler dopo update non riuscita: {e}")

            return {
                "status": "updated",
                "automation_id": saved.get("id"),
                "name": saved.get("name"),
                "version": saved.get("version"),
                "enabled": saved.get("enabled"),
                "message": f"Automazione '{saved.get('name')}' aggiornata con successo (versione {saved.get('version')})!",
            }
        except Exception as e:
            return {"error": f"Errore durante l'aggiornamento dell'automazione: {str(e)}"}

    def _trigger_run(self, automation_id: str, dry_run: bool = False) -> Dict[str, Any]:
        """Avvia la run e restituisce subito (ISS-45): la run gira in un thread suo con un contesto vuoto, così non tiene
        bloccato il turno della chat e uno stop della chat non svuota le chiamate al modello dei suoi step."""
        if not automation_id:
            return {"error": "automation_id obbligatorio."}

        try:
            # Import locale: il runner dipende (tramite gli step agentici) dal registry che contiene questo tool
            from app.automations.models import TriggerType
            from app.automations.runner import AutomationRunner
            runner = AutomationRunner(db_path=settings.automations_db_path)
            run = runner.start_run(
                automation_id,
                trigger_type=TriggerType.MANUAL,
                trigger_payload={"triggered_by": "agent_chat"},
                dry_run=dry_run,
            )
            threading.Thread(target=contextvars.Context().run, args=(runner.execute_run, run.run_id),
                             name=f"run-{run.run_id}", daemon=True).start()
            return {
                "status": "started",
                "run_id": run.run_id,
                "automation_id": automation_id,
                "is_dry_run": dry_run,
                "message": (f"Esecuzione ({'Dry-Run' if dry_run else 'Standard'}) avviata in background: "
                            "l'esito si vede nella vista Automazioni."),
            }
        except Exception as e:
            return {"error": f"Errore avvio automazione '{automation_id}': {str(e)}"}
