"""Artefatti prodotti dalle run (`artifacts`)."""
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.automations.db.connection import get_db_connection
from app.core.config import settings

logger = logging.getLogger("automations.db")

# La run virtuale degli artefatti che non vengono da una run: quelli salvati in chat o da un task
DIRECT_RUN_ID = "manual_or_direct"
SOURCE_CHAT = "chat"
SOURCE_AUTOMATION = "automation"
# Gli artefatti "da chat": legati a una conversazione o a un task, o salvati fuori da ogni run (anche prima di W24)
_CHAT_SQL = f"(a.thread_id IS NOT NULL OR a.task_id IS NOT NULL OR a.run_id = '{DIRECT_RUN_ID}')"
# I nomi con cui il modello chiama il tool che salva un artefatto
SAVE_TOOL_NAMES = frozenset({"save_artifact", "save_report", "file_write", "write_file", "save_file", "save_briefing_artifact"})


def artifact_source(art: Dict[str, Any]) -> str:
    """`chat` per un artefatto salvato in una conversazione o in un task, `automation` per quello di una run vera."""
    if art.get("thread_id") or art.get("task_id") or art.get("run_id") == DIRECT_RUN_ID:
        return SOURCE_CHAT
    return SOURCE_AUTOMATION


def stored_file(storage_uri: Optional[str]) -> Optional[Path]:
    """Il file di un artefatto, se c'è ed è nella directory degli artefatti. L'indirizzo può venire da uno script: da qui non
    si legge, non si scarica e non si cancella nient'altro."""
    if not storage_uri:
        return None
    path = Path(storage_uri).resolve()
    return path if path.is_file() and path.is_relative_to(Path(settings.artifacts_dir).resolve()) else None


def read_content(storage_uri: Optional[str]) -> str:
    file = stored_file(storage_uri)
    try:
        return file.read_text(encoding="utf-8", errors="replace") if file else ""
    except OSError:
        return ""


def remove_file(storage_uri: Optional[str]) -> None:
    file = stored_file(storage_uri)
    if file:
        try:
            file.unlink()
        except OSError as e:
            logger.warning(f"File dell'artefatto non cancellato: {type(e).__name__}")


def _file_size(storage_uri: Optional[str]) -> int:
    file = stored_file(storage_uri)
    try:
        return file.stat().st_size if file else 0
    except OSError:
        return 0


def save_artifact(artifact_data: Dict[str, Any], db_path: Optional[str] = None) -> Dict[str, Any]:
    conn = get_db_connection(db_path)
    run_id = artifact_data.get("run_id") or DIRECT_RUN_ID
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT 1 FROM automation_runs WHERE run_id = ?", (run_id,))
        if not cursor.fetchone():
            cursor.execute("""
                INSERT OR IGNORE INTO automation_definitions (id, name, description, enabled, spec_json)
                VALUES ('system_manual', 'System Manual Actions', 'Automazione virtuale di sistema', 1, '{}')
            """)
            cursor.execute("""
                INSERT OR IGNORE INTO automation_runs (
                    run_id, automation_id, version_applied, trigger_type, status, started_at
                ) VALUES (?, 'system_manual', 1, 'manual', 'completed', ?)
            """, (run_id, datetime.now(timezone.utc).isoformat()))
            conn.commit()

        cursor.execute("""
            INSERT INTO artifacts (
                artifact_id, run_id, step_run_id, name, type, mime_type, storage_uri, checksum_sha256,
                is_preserved, is_favorite, created_at, thread_id, message_id, task_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(artifact_id) DO UPDATE SET
                name = excluded.name,
                type = excluded.type,
                mime_type = excluded.mime_type,
                storage_uri = excluded.storage_uri,
                checksum_sha256 = excluded.checksum_sha256,
                is_preserved = excluded.is_preserved,
                is_favorite = excluded.is_favorite,
                thread_id = COALESCE(excluded.thread_id, artifacts.thread_id),
                message_id = COALESCE(excluded.message_id, artifacts.message_id),
                task_id = COALESCE(excluded.task_id, artifacts.task_id)
        """, (
            artifact_data["artifact_id"],
            run_id,
            artifact_data.get("step_run_id"),
            artifact_data.get("title") or artifact_data.get("name", "Report Automazione"),
            artifact_data.get("type", "report"),
            artifact_data.get("mime_type", "text/plain"),
            artifact_data["storage_uri"],
            artifact_data.get("checksum_sha256"),
            1 if artifact_data.get("is_preserved") else 0,
            1 if artifact_data.get("is_favorite") else 0,
            artifact_data.get("created_at", datetime.now(timezone.utc).isoformat()),
            artifact_data.get("thread_id"),
            artifact_data.get("message_id"),
            artifact_data.get("task_id"),
        ))
        conn.commit()
    finally:
        conn.close()
    return artifact_data


def get_artifact(artifact_id: str, db_path: Optional[str] = None, include_content: bool = True) -> Optional[Dict[str, Any]]:
    """L'artefatto con i dati della run; `content` è il testo del file (vuoto con `include_content=False`, per le schede)."""
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT
                a.*,
                r.automation_id,
                d.name as automation_name,
                r.status as run_status
            FROM artifacts a
            LEFT JOIN automation_runs r ON a.run_id = r.run_id
            LEFT JOIN automation_definitions d ON r.automation_id = d.id
            WHERE a.artifact_id = ?
        """, (artifact_id,))
        row = cursor.fetchone()
        if not row:
            return None
        art = dict(row)
        if not art.get("title") and art.get("name"):
            art["title"] = art["name"]
        art["is_preserved"] = bool(art.get("is_preserved", 0))
        art["is_favorite"] = bool(art.get("is_favorite", 0))
        art["source"] = artifact_source(art)
        art["size"] = _file_size(art.get("storage_uri"))
        if not include_content:
            art["content"] = ""
        elif "content" not in art or not art["content"]:
            art["content"] = read_content(art.get("storage_uri"))
        return art
    finally:
        conn.close()


def list_artifacts(run_id: str, db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    """Elenca tutti gli artefatti associati a una run."""
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM artifacts WHERE run_id = ? ORDER BY created_at ASC", (run_id,))
        rows = cursor.fetchall()
        results = []
        for r in rows:
            art = dict(r)
            art["is_preserved"] = bool(art.get("is_preserved", 0))
            art["is_favorite"] = bool(art.get("is_favorite", 0))
            results.append(art)
        return results
    finally:
        conn.close()


def list_all_artifacts(automation_id: Optional[str] = None, type: Optional[str] = None,
                       query: Optional[str] = None, search: Optional[str] = None,
                       favorite_only: bool = False, starred_only: bool = False,
                       preserved_only: bool = False, limit: int = 50, offset: int = 0,
                       thread_id: Optional[str] = None, source: Optional[str] = None,
                       db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    """Elenca tutti gli artefatti del sistema con filtri, unendo informazioni sull'automazione associata.

    `thread_id`: solo quelli salvati in quella conversazione (anche da un suo task). `source`: `chat` o `automation`."""
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        sql_query = """
            SELECT
                a.artifact_id, a.run_id, a.step_run_id, a.name, a.type, a.mime_type,
                a.storage_uri, a.checksum_sha256, a.is_preserved, a.is_favorite, a.created_at,
                a.thread_id, a.message_id, a.task_id,
                r.automation_id,
                d.name as automation_name,
                r.status as run_status
            FROM artifacts a
            LEFT JOIN automation_runs r ON a.run_id = r.run_id
            LEFT JOIN automation_definitions d ON r.automation_id = d.id
        """
        where = []
        params: List[Any] = []
        if automation_id:
            where.append("r.automation_id = ?")
            params.append(automation_id)
        if type:
            where.append("a.type = ?")
            params.append(type)
        if thread_id:
            where.append("a.thread_id = ?")
            params.append(thread_id)
        if source == SOURCE_CHAT:
            where.append(_CHAT_SQL)
        elif source == SOURCE_AUTOMATION:
            where.append(f"NOT {_CHAT_SQL}")
        search_term = query or search
        if search_term:
            where.append("(a.name LIKE ? OR d.name LIKE ?)")
            params.extend([f"%{search_term}%", f"%{search_term}%"])
        if favorite_only or starred_only:
            where.append("a.is_favorite = 1")
        if preserved_only:
            where.append("a.is_preserved = 1")

        if where:
            sql_query += " WHERE " + " AND ".join(where)

        sql_query += " ORDER BY a.created_at DESC LIMIT ? OFFSET ?"
        params.extend([limit, offset])

        cursor.execute(sql_query, tuple(params))
        results = []
        for row in cursor.fetchall():
            art = dict(row)
            art["title"] = art["name"]
            art["is_preserved"] = bool(art.get("is_preserved", 0))
            art["is_favorite"] = bool(art.get("is_favorite", 0))
            art["source"] = artifact_source(art)
            art["size"] = _file_size(art.get("storage_uri"))
            results.append(art)
        return results
    finally:
        conn.close()


def saved_artifact_ids(trace: Any) -> List[str]:
    """Gli id degli artefatti che i passi `save_artifact` di una traccia hanno salvato (dal risultato di ogni passo)."""
    ids: List[str] = []
    for step in trace if isinstance(trace, list) else []:
        if not isinstance(step, dict) or step.get("tool_name") not in SAVE_TOOL_NAMES:
            continue
        result = step.get("result")
        art_id = result.get("artifact_id") if isinstance(result, dict) else None
        if isinstance(art_id, str) and art_id and art_id not in ids:
            ids.append(art_id)
    return ids


def link_artifacts_to_message(thread_id: str, message_id: str, trace: Any, db_path: Optional[str] = None) -> int:
    """Scrive `message_id` sugli artefatti salvati dai passi della traccia di un messaggio dell'assistente, se sono
    della stessa conversazione (o di un suo task). Restituisce quanti ne ha collegati."""
    ids = saved_artifact_ids(trace)
    if not ids or not thread_id or not message_id:
        return 0
    conn = get_db_connection(db_path)
    try:
        marks = ",".join("?" for _ in ids)
        cursor = conn.execute(
            f"UPDATE artifacts SET message_id = ? WHERE thread_id = ? AND artifact_id IN ({marks})",
            (message_id, thread_id, *ids),
        )
        conn.commit()
        return cursor.rowcount
    finally:
        conn.close()


def get_latest_artifact_for_automation(automation_id: str, db_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Recupera l'ultimo artefatto generato per una specifica automazione."""
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT a.artifact_id
            FROM artifacts a
            JOIN automation_runs r ON a.run_id = r.run_id
            WHERE r.automation_id = ?
            ORDER BY a.created_at DESC LIMIT 1
        """, (automation_id,))
        row = cursor.fetchone()
        if not row:
            return None
        return get_artifact(row["artifact_id"], db_path=db_path)
    finally:
        conn.close()


def toggle_artifact_favorite(artifact_id: str, is_favorite: Optional[bool] = None, db_path: Optional[str] = None) -> Optional[bool]:
    """Imposta, rimuove o inverte lo stato preferito (star) da un artefatto."""
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        if is_favorite is None:
            cursor.execute("SELECT is_favorite FROM artifacts WHERE artifact_id = ?", (artifact_id,))
            row = cursor.fetchone()
            if not row:
                return None
            new_val = 0 if row["is_favorite"] else 1
        else:
            new_val = 1 if is_favorite else 0
        cursor.execute("UPDATE artifacts SET is_favorite = ? WHERE artifact_id = ?", (new_val, artifact_id))
        conn.commit()
        return bool(new_val)
    finally:
        conn.close()


def toggle_artifact_preserve(artifact_id: str, is_preserved: Optional[bool] = None, db_path: Optional[str] = None) -> Optional[bool]:
    """Imposta, rimuove o inverte la protezione da eliminazione su un artefatto."""
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        if is_preserved is None:
            cursor.execute("SELECT is_preserved FROM artifacts WHERE artifact_id = ?", (artifact_id,))
            row = cursor.fetchone()
            if not row:
                return None
            new_val = 0 if row["is_preserved"] else 1
        else:
            new_val = 1 if is_preserved else 0
        cursor.execute("UPDATE artifacts SET is_preserved = ? WHERE artifact_id = ?", (new_val, artifact_id))
        conn.commit()
        return bool(new_val)
    finally:
        conn.close()


def delete_artifact(artifact_id: str, force: bool = False, db_path: Optional[str] = None) -> bool:
    """Elimina definitivamente un artefatto e il suo file corrispondente su disco se non preservato."""
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT storage_uri, is_preserved FROM artifacts WHERE artifact_id = ?", (artifact_id,))
        row = cursor.fetchone()
        if not row:
            return False
        if bool(row["is_preserved"]) and not force:
            return False
        remove_file(row["storage_uri"])
        cursor.execute("DELETE FROM artifacts WHERE artifact_id = ?", (artifact_id,))
        conn.commit()
        return cursor.rowcount > 0
    finally:
        conn.close()
