"""Cosa il hub ha mandato a una chat e per chi (T2_CONTRACT, punti 2 e 3), nel database delle conversazioni come
`channel_threads`.

- `channel_messages`: `(canale, chat, id del messaggio) -> task_id`. La risposta immediata di un task, i suoi messaggi di
  stato e le sue notifiche: un messaggio che risponde a uno di questi è una nota per quel task.
- `channel_approvals`: le richieste di approvazione mandate a una chat. Un pulsante di approvazione vale solo nella chat
  a cui la richiesta è stata mandata.

Le righe valgono 7 giorni; quelle più vecchie si cancellano quando se ne scrive una nuova.
"""
import sqlite3
import time
from typing import Iterable, Optional

from app.core.config import settings

RETENTION_SECONDS = 7 * 24 * 3600


def _get_conn():
    return sqlite3.connect(settings.checkpoint_db_path)


def init_db() -> None:
    conn = _get_conn()
    try:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS channel_messages (
                channel TEXT NOT NULL,
                chat_id TEXT NOT NULL,
                message_id TEXT NOT NULL,
                task_id TEXT NOT NULL,
                created_at REAL NOT NULL,
                PRIMARY KEY (channel, chat_id, message_id)
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS channel_approvals (
                channel TEXT NOT NULL,
                chat_id TEXT NOT NULL,
                request_id TEXT NOT NULL,
                created_at REAL NOT NULL,
                PRIMARY KEY (channel, chat_id, request_id)
            )
        """)
        conn.commit()
    finally:
        conn.close()


def _prune(conn: sqlite3.Connection, now: float) -> None:
    for table in ("channel_messages", "channel_approvals"):
        conn.execute(f"DELETE FROM {table} WHERE created_at < ?", (now - RETENTION_SECONDS,))


def remember(channel: str, chat_id: str, message_ids: Iterable[str], task_id: str) -> None:
    """I messaggi mandati alla chat che parlano del task."""
    ids = [str(m) for m in message_ids if m is not None]
    if not ids:
        return
    now = time.time()
    conn = _get_conn()
    try:
        _prune(conn, now)
        conn.executemany("INSERT OR REPLACE INTO channel_messages (channel, chat_id, message_id, task_id, created_at) "
                         "VALUES (?, ?, ?, ?, ?)", [(channel, str(chat_id), m, task_id, now) for m in ids])
        conn.commit()
    finally:
        conn.close()


def task_for(channel: str, chat_id: str, message_id: str) -> Optional[str]:
    """Il task di un messaggio mandato a questa chat negli ultimi 7 giorni, o None."""
    conn = _get_conn()
    try:
        row = conn.execute("SELECT task_id FROM channel_messages WHERE channel = ? AND chat_id = ? AND message_id = ? "
                           "AND created_at >= ?", (channel, str(chat_id), str(message_id),
                                                   time.time() - RETENTION_SECONDS)).fetchone()
        return row[0] if row else None
    finally:
        conn.close()


def remember_approval(channel: str, chat_id: str, request_id: str) -> None:
    now = time.time()
    conn = _get_conn()
    try:
        _prune(conn, now)
        conn.execute("INSERT OR REPLACE INTO channel_approvals (channel, chat_id, request_id, created_at) VALUES (?, ?, ?, ?)",
                     (channel, str(chat_id), request_id, now))
        conn.commit()
    finally:
        conn.close()


def approval_sent(channel: str, chat_id: str, request_id: str) -> bool:
    """La richiesta è stata mandata a questa chat (negli ultimi 7 giorni)."""
    conn = _get_conn()
    try:
        return conn.execute("SELECT 1 FROM channel_approvals WHERE channel = ? AND chat_id = ? AND request_id = ? "
                            "AND created_at >= ?", (channel, str(chat_id), request_id,
                                                    time.time() - RETENTION_SECONDS)).fetchone() is not None
    finally:
        conn.close()
