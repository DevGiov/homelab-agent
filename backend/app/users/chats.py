"""Le conversazioni salvate di chi non è l'amministratore (U4_ROLES_CONTRACT): un database per utente, accanto a `users.db`.

Nessuna query dell'applicazione apre questi file: memoria, ricerca, episodi e proposte dell'amministratore non hanno un filtro
da ricordare, non trovano niente. Durante un turno la conversazione sta in memoria (`incognito_store`); qui restano i testi e
la loro etichetta. L'utente viene sempre dalla sessione, quindi l'id di una conversazione vale solo dentro il suo file."""
import re
import shutil
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.core.config import settings

TITLE_CHARS = 60
_USER_ID = re.compile(r"[0-9a-f]{32}")


def _folder(user_id: str) -> Path:
    if not _USER_ID.fullmatch(user_id or ""):
        raise ValueError("id di utente non valido")
    return Path(settings.users_db_path).parent / "users" / user_id


def _connect(user_id: str, *, create: bool = False) -> Optional[sqlite3.Connection]:
    """None se l'utente non ha mai salvato niente: leggere non crea file."""
    path = _folder(user_id) / "chats.db"
    if not path.exists():
        if not create:
            return None
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS chats (id TEXT PRIMARY KEY, title TEXT NOT NULL, updated_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
            sender TEXT NOT NULL,
            text TEXT NOT NULL,
            label TEXT NOT NULL,
            at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_messages_chat ON messages(chat_id, id);
    """)
    return conn


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def create(user_id: str, first_message: str) -> str:
    title = " ".join(first_message.split())
    title = title if len(title) <= TITLE_CHARS else title[:TITLE_CHARS].rstrip() + "…"
    chat_id = uuid.uuid4().hex
    with closing(_connect(user_id, create=True)) as conn, conn:
        conn.execute("INSERT INTO chats VALUES (?, ?, ?)", (chat_id, title, _now()))
    return chat_id


def append(user_id: str, chat_id: str, sender: str, text: str, label: str) -> bool:
    """False se nel frattempo la conversazione, o l'utente, non c'è più: non rinasce."""
    conn = _connect(user_id)
    if conn is None:
        return False
    with closing(conn), conn:
        if not conn.execute("UPDATE chats SET updated_at = ? WHERE id = ?", (_now(), chat_id)).rowcount:
            return False
        conn.execute("INSERT INTO messages (chat_id, sender, text, label, at) VALUES (?, ?, ?, ?, ?)",
                     (chat_id, sender, text, label, _now()))
    return True


def list_chats(user_id: str) -> List[Dict[str, Any]]:
    conn = _connect(user_id)
    if conn is None:
        return []
    with closing(conn):
        return [dict(row) for row in conn.execute("SELECT id, title, updated_at FROM chats ORDER BY updated_at DESC, rowid DESC")]


def read(user_id: str, chat_id: str) -> Optional[Dict[str, Any]]:
    """{id, title, messages: [{sender, text, label, at}]}, o None."""
    conn = _connect(user_id)
    if conn is None:
        return None
    with closing(conn):
        chat = conn.execute("SELECT id, title FROM chats WHERE id = ?", (chat_id,)).fetchone()
        if chat is None:
            return None
        rows = conn.execute("SELECT sender, text, label, at FROM messages WHERE chat_id = ? ORDER BY id", (chat_id,))
        return {**dict(chat), "messages": [dict(row) for row in rows]}


def delete(user_id: str, chat_id: str) -> bool:
    conn = _connect(user_id)
    if conn is None:
        return False
    with closing(conn), conn:
        return conn.execute("DELETE FROM chats WHERE id = ?", (chat_id,)).rowcount > 0


def purge(user_id: str, keep_days: int) -> None:
    """Toglie le conversazioni ferme da più di `keep_days` giorni; con 0, tutte (il ruolo non le conserva più)."""
    conn = _connect(user_id)
    if conn is None:
        return
    before = (datetime.now(timezone.utc) - timedelta(days=keep_days)).isoformat(timespec="seconds") if keep_days else "9999"
    with closing(conn), conn:
        conn.execute("DELETE FROM chats WHERE updated_at < ?", (before,))


def users_with_files() -> List[str]:
    folder = Path(settings.users_db_path).parent / "users"
    return [path.name for path in folder.iterdir() if _USER_ID.fullmatch(path.name)] if folder.is_dir() else []


def forget_user(user_id: str) -> None:
    """Se una scrittura in corso lascia un file, lo toglie `store.sweep_chats`."""
    if _USER_ID.fullmatch(user_id or ""):
        shutil.rmtree(_folder(user_id), ignore_errors=True)
