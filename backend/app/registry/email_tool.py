"""Registry per strumenti di gestione email e reportistica.

Fornisce tool per:
- Lettura email recenti/non lette e di un messaggio intero (IMAP in sola lettura, tutte le caselle)
- Creazione e salvataggio bozze (Draft) — Auto-send categoricamente DISABILITATO
- Salvataggio di artefatti Markdown per briefing e report
"""

import logging
import os
import re
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.automations.db import artifacts as artifacts_db
from app.core.config import settings
from app.core.local_time import local_iso
from app.integrations import imap, mail_text
from app.integrations.manager import get_integration_manager
from app.registry.base import BaseToolRegistry

logger = logging.getLogger("registry.email")

SNIPPET_CHARS = 200
BODY_CHARS = 8000
MAX_EMAILS = 100
FETCH_SECONDS = 60.0  # per tutte le caselle insieme
NOT_CONFIGURED = "Nessuna casella di posta configurata. L'utente la aggiunge da Automazioni > Integrazioni."


def _accounts() -> List[imap.Account]:
    """Le caselle delle Integrazioni; senza, quella dell'ambiente."""
    try:
        found = get_integration_manager().email_accounts()
    except Exception as e:
        logger.warning(f"Integrazioni non leggibili ({type(e).__name__})")
        found = []
    if found or not (os.getenv("IMAP_HOST") and os.getenv("IMAP_USER") and os.getenv("IMAP_PASSWORD")):
        return found
    return [imap.account("env", "Email (.env)", {"imap_host": os.getenv("IMAP_HOST"), "imap_user": os.getenv("IMAP_USER"),
                                                 "imap_port": os.getenv("IMAP_PORT")},
                         {"imap_password": os.getenv("IMAP_PASSWORD")})]


def _chosen(accounts: List[imap.Account], wanted: str) -> List[imap.Account]:
    return [a for a in accounts if not wanted.strip() or a.matches(wanted)]


def _no_such(accounts: List[imap.Account]) -> str:
    return f"Nessuna casella con quel nome. Caselle: {', '.join(a.name for a in accounts)}."


class EmailRegistry(BaseToolRegistry):
    """Tool Registry per operazioni email e briefing."""

    def __init__(self):
        self._saved_drafts: List[Dict[str, Any]] = []

    @property
    def name(self) -> str:
        return "email"

    def get_tools(self) -> List[Dict[str, Any]]:
        return [
            {
                "name": "email_fetch_unread",
                "description": "Recupera le email recenti o non lette dalle caselle di posta dell'utente (IMAP), senza "
                               "segnarle come lette. Ogni email dice da quale casella viene (`account`) e ha un `id`.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "max_emails": {
                            "type": "integer",
                            "description": "Numero massimo di email da recuperare (default 20)",
                            "default": 20,
                        },
                        "unread_only": {
                            "type": "boolean",
                            "description": "Se True recupera solo le non lette, altrimenti tutte le recenti",
                            "default": True,
                        },
                        "account": {
                            "type": "string",
                            "description": "Nome o indirizzo della casella; senza, tutte",
                        },
                    },
                },
            },
            {
                "name": "email_read",
                "description": "Legge il testo di una email (al massimo 8000 caratteri), senza segnarla come letta.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "account": {
                            "type": "string",
                            "description": "Nome o indirizzo della casella (`account` di email_fetch_unread)",
                        },
                        "id": {"type": "string", "description": "L'`id` dell'email"},
                    },
                    "required": ["id"],
                },
            },
            {
                "name": "email_create_draft",
                "description": "Crea e salva una bozza di risposta (Draft). NOTA DI SICUREZZA: Nessuna email viene mai inviata automaticamente.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "to": {"type": "string", "description": "Indirizzo email del destinatario"},
                        "subject": {"type": "string", "description": "Oggetto della bozza"},
                        "body": {"type": "string", "description": "Corpo del messaggio della bozza"},
                        "reply_to_id": {"type": "string", "description": "ID dell'email a cui si risponde (opzionale)"},
                    },
                    "required": ["to", "subject", "body"],
                },
            },
            {
                "name": "save_briefing_artifact",
                "description": "Salva un report di briefing in formato Markdown nel database e nell'archivio artefatti.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string", "description": "Titolo del briefing / report"},
                        "content": {"type": "string", "description": "Contenuto Markdown del report"},
                        "content_source": {"type": "string", "description": "Origine o riferimento del testo (opzionale)"},
                    },
                    "required": ["title"],
                },
            },
        ]

    def execute_tool(self, tool_name: str, args: Dict[str, Any]) -> Any:
        if tool_name == "email_fetch_unread":
            return self._fetch_unread(
                max_emails=int(args.get("max_emails", 20)),
                unread_only=bool(args.get("unread_only", True)),
                account=str(args.get("account") or ""),
            )
        elif tool_name == "email_read":
            return self._read(account=str(args.get("account") or ""), email_id=str(args.get("id") or "").strip())
        elif tool_name == "email_create_draft":
            return self._create_draft(
                to=str(args.get("to", "")),
                subject=str(args.get("subject", "")),
                body=str(args.get("body", "")),
                reply_to_id=args.get("reply_to_id")
            )
        elif tool_name == "save_briefing_artifact":
            return self._save_artifact(
                title=str(args.get("title", "Email Briefing Report")),
                content=args.get("content") or args.get("content_source") or "",
                run_id=args.get("run_id") or args.get("_run_id"),
                step_run_id=args.get("step_run_id") or args.get("_step_run_id"),
            )
        else:
            return {"error": f"Tool '{tool_name}' non gestito da {self.name}"}

    def _fetch_unread(self, max_emails: int = 20, unread_only: bool = True, account: str = "") -> Dict[str, Any]:
        """Le email di tutte le caselle (o di `account`), dalla più recente. Una casella che non risponde non ferma le
        altre: il suo errore sta in `errors`."""
        accounts = _accounts()
        if not accounts:
            # Mai email di esempio: il modello le racconterebbe come vere
            return {"error": NOT_CONFIGURED, "emails": [], "count": 0, "source": "not_configured"}
        chosen = _chosen(accounts, account)
        if not chosen:
            return {"error": _no_such(accounts), "emails": [], "count": 0, "source": "unknown_account"}
        limit = max(1, min(max_emails, MAX_EMAILS))
        deadline = time.monotonic() + FETCH_SECONDS
        found, errors = [], []  # found: (data, email)
        for box in chosen:
            try:
                with imap.examine(box, "INBOX", max(deadline - time.monotonic(), 1.0)) as folder:
                    for uid in reversed(folder.search("UNSEEN" if unread_only else "ALL")[-limit:]):
                        fetched = folder.fetch(uid)
                        message = mail_text.read(fetched.raw, SNIPPET_CHARS) if fetched else None
                        if message:
                            at = message.date or fetched.received
                            found.append((at.timestamp() if at else 0.0, {
                                "id": str(uid),
                                "account": box.name,
                                "from": message.sender or "Sconosciuto",
                                "subject": message.subject or "(Nessun oggetto)",
                                "date": local_iso(message.date) or message.date_text,
                                "body_snippet": " ".join(message.text.split()),
                                "unread": not fetched.seen,
                            }))
            except imap.MailError as e:
                logger.warning(f"Casella '{box.id}' non letta: {e}")
                errors.append({"account": box.name, "error": str(e)})
        emails = [item for _, item in sorted(found, key=lambda pair: pair[0], reverse=True)][:limit]
        result: Dict[str, Any] = {"emails": emails, "count": len(emails), "source": "imap"}
        if errors:
            result["errors"] = errors
            if len(errors) == len(chosen) and not emails:
                reasons = "; ".join(f"{e['account']}: {e['error']}" for e in errors)
                result.update(error=f"Errore connessione IMAP ({reasons}). Verifica la tab 'Integrazioni'.",
                              source="imap_failed")
        if not emails and "error" not in result:
            result["message"] = "Nessuna email trovata con i criteri specificati."
        return result

    def _read(self, account: str, email_id: str) -> Dict[str, Any]:
        """Il testo di un messaggio. L'id è l'UID: solo cifre, perché finisce in un comando."""
        if not re.fullmatch(r"[0-9]{1,10}", email_id):
            return {"error": "L'id di una email è il numero dato da email_fetch_unread."}
        accounts = _accounts()
        if not accounts:
            return {"error": NOT_CONFIGURED}
        chosen = _chosen(accounts, account)
        if len(chosen) != 1:
            if not chosen:
                return {"error": _no_such(accounts)}
            return {"error": f"Indica la casella (`account`): {', '.join(a.name for a in chosen)}."}
        box = chosen[0]
        try:
            with imap.examine(box, "INBOX") as folder:
                fetched = folder.fetch(int(email_id))
        except imap.MailError as e:
            logger.warning(f"Casella '{box.id}' non letta: {e}")
            return {"error": str(e)}
        message = mail_text.read(fetched.raw, BODY_CHARS) if fetched else None
        if message is None:
            return {"error": "Email non trovata o illeggibile."}
        return {"id": email_id, "account": box.name, "from": message.sender or "Sconosciuto",
                "subject": message.subject or "(Nessun oggetto)", "date": local_iso(message.date) or message.date_text,
                "body": message.text,
                "attachments": list(message.attachments), "source": "imap"}

    def _create_draft(self, to: str, subject: str, body: str, reply_to_id: Optional[str] = None) -> Dict[str, Any]:
        """Registra la bozza localmente garantendo che NON venga eseguito alcun invio automatico."""
        draft_id = f"draft_{uuid.uuid4().hex[:8]}"
        draft_record = {
            "draft_id": draft_id,
            "to": to,
            "subject": subject,
            "body": body,
            "reply_to_id": reply_to_id,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "status": "draft_saved",
        }
        self._saved_drafts.append(draft_record)
        logger.info(f"Bozza creata con ID '{draft_id}' per '{to}'. Invio automatico disabilitato.")
        return {
            "draft_id": draft_id,
            "to": to,
            "subject": subject,
            "status": "draft_saved",
            "warning": "Bozza creata con successo. Nessuna email è stata inviata (auto-send categoricamente disabilitato).",
        }

    def _save_artifact(self, title: str, content: str, run_id: Optional[str] = None, step_run_id: Optional[str] = None) -> Dict[str, Any]:
        """Salva il report Markdown dell'automazione."""
        artifact_id = f"art_{uuid.uuid4().hex[:10]}"
        now_str = datetime.now(timezone.utc).isoformat()
        eff_run_id = run_id or "manual_or_direct"
        storage_uri = str(Path(settings.artifacts_dir) / f"{artifact_id}.md")

        try:
            p = Path(storage_uri)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(str(content), encoding="utf-8")
        except Exception:
            storage_uri = f"db://artifacts/{artifact_id}"

        # Tenta il salvataggio su tabella DB 'artifacts' se disponibile
        try:
            artifacts_db.save_artifact({
                "artifact_id": artifact_id,
                "run_id": eff_run_id,
                "step_run_id": step_run_id,
                "name": title,
                "type": "report",
                "mime_type": "text/markdown",
                "storage_uri": storage_uri,
                "created_at": now_str,
            })
        except Exception as e:
            logger.debug(f"Salvataggio artefatto su DB non riuscito o opzionale: {e}")

        return {
            "artifact_id": artifact_id,
            "run_id": eff_run_id,
            "title": title,
            "content": content,
            "storage_uri": storage_uri,
            "status": "saved",
            "format": "markdown",
            "length": len(content),
            "created_at": now_str,
        }
