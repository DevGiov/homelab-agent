"""Utenti, sessioni e chiavi con nome, in `users.db`. Di sessioni e chiavi si salva solo l'impronta: il valore lo vede una
volta chi lo riceve. Un'altra copia del processo (`python -m app.users`) può cambiare questi dati: si rileggono sempre."""
import hashlib
import secrets
import sqlite3
import uuid
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from app.core.config import settings
from app.users import passwords

SESSION_IDLE = timedelta(days=30)
SESSION_MAX = timedelta(days=90)
_TOUCH_EVERY = timedelta(minutes=10)  # quanto spesso si aggiorna l'ultimo uso


@dataclass(frozen=True)
class User:
    id: str
    name: str
    created_at: str
    password_changed_at: str
    password_hash: str = field(repr=False)


class Exists(Exception):
    """C'è già un utente (alla creazione del primo), o una chiave con quel nome."""


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(settings.users_db_path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db() -> None:
    with closing(_connect()) as conn, conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL UNIQUE COLLATE NOCASE,
                password_hash TEXT NOT NULL,
                created_at TEXT NOT NULL,
                password_changed_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sessions (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                token_hash TEXT NOT NULL UNIQUE,
                client TEXT NOT NULL,
                created_at TEXT NOT NULL,
                last_used_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS access_keys (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                name TEXT NOT NULL COLLATE NOCASE,
                key_hash TEXT NOT NULL UNIQUE,
                created_at TEXT NOT NULL,
                last_used_at TEXT,
                UNIQUE (user_id, name)
            );
        """)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(when: datetime) -> str:
    return when.isoformat(timespec="seconds")


def _digest(value: str) -> str:
    # Valori casuali e lunghi: non serve una derivazione lenta come per una password
    return hashlib.sha256(value.encode()).hexdigest()


def _user(row: Optional[sqlite3.Row]) -> Optional[User]:
    return User(**dict(row)) if row else None


# --- Utenti ---

def active() -> bool:
    """Esiste almeno un utente: da quel momento si entra solo con un accesso."""
    with closing(_connect()) as conn:
        return conn.execute("SELECT 1 FROM users LIMIT 1").fetchone() is not None


def by_name(name: str) -> Optional[User]:
    with closing(_connect()) as conn:
        return _user(conn.execute("SELECT * FROM users WHERE name = ?", (name,)).fetchone())


def create_first(name: str, password: str) -> User:
    """Il primo utente. `Exists` se nel frattempo ne è nato uno: il controllo e la scrittura sono la stessa istruzione."""
    now = _iso(_now())
    user = User(uuid.uuid4().hex, name, now, now, passwords.hash_password(password))
    with closing(_connect()) as conn, conn:
        done = conn.execute("INSERT INTO users (id, name, password_hash, created_at, password_changed_at) "
                            "SELECT ?, ?, ?, ?, ? WHERE NOT EXISTS (SELECT 1 FROM users)",
                            (user.id, name, user.password_hash, now, now)).rowcount
    if not done:
        raise Exists
    return user


def set_password(user_id: str, password: str, keep_session: Optional[str] = None) -> None:
    """La password nuova chiude tutte le sessioni, tranne quella di chi la sta cambiando."""
    with closing(_connect()) as conn, conn:
        conn.execute("UPDATE users SET password_hash = ?, password_changed_at = ? WHERE id = ?",
                     (passwords.hash_password(password), _iso(_now()), user_id))
        conn.execute("DELETE FROM sessions WHERE user_id = ? AND id IS NOT ?", (user_id, keep_session))


# --- Sessioni ---

def open_session(user_id: str, client: str) -> str:
    """Il valore del cookie. Le sessioni scadute, di chiunque, si cancellano qui."""
    token, now = secrets.token_urlsafe(32), _now()
    with closing(_connect()) as conn, conn:
        conn.execute("DELETE FROM sessions WHERE last_used_at <= ? OR created_at <= ?",
                     (_iso(now - SESSION_IDLE), _iso(now - SESSION_MAX)))
        conn.execute("INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?)",
                     (uuid.uuid4().hex, user_id, _digest(token), client, _iso(now), _iso(now)))
    return token


def session_user(token: str) -> Optional[Tuple[User, str]]:
    """L'utente e l'id della sessione aperta con questo cookie, o None."""
    now = _now()
    with closing(_connect()) as conn, conn:
        row = conn.execute("SELECT id, user_id, last_used_at FROM sessions WHERE token_hash = ? AND last_used_at > ? "
                           "AND created_at > ?", (_digest(token), _iso(now - SESSION_IDLE), _iso(now - SESSION_MAX))).fetchone()
        if row is None:
            return None
        if row["last_used_at"] <= _iso(now - _TOUCH_EVERY):
            conn.execute("UPDATE sessions SET last_used_at = ? WHERE id = ?", (_iso(now), row["id"]))
        user = _user(conn.execute("SELECT * FROM users WHERE id = ?", (row["user_id"],)).fetchone())
        return (user, row["id"]) if user else None


def session_open(session_id: str) -> bool:
    now = _now()
    with closing(_connect()) as conn:
        return conn.execute("SELECT 1 FROM sessions WHERE id = ? AND last_used_at > ? AND created_at > ?",
                            (session_id, _iso(now - SESSION_IDLE), _iso(now - SESSION_MAX))).fetchone() is not None


def list_sessions(user_id: str) -> List[Dict[str, Any]]:
    now = _now()
    with closing(_connect()) as conn:
        return [dict(row) for row in conn.execute(
            "SELECT id, client, created_at, last_used_at FROM sessions WHERE user_id = ? AND last_used_at > ? "
            "AND created_at > ? ORDER BY last_used_at DESC, rowid DESC",
            (user_id, _iso(now - SESSION_IDLE), _iso(now - SESSION_MAX)))]


def close_session(user_id: str, session_id: str) -> bool:
    with closing(_connect()) as conn, conn:
        return conn.execute("DELETE FROM sessions WHERE user_id = ? AND id = ?", (user_id, session_id)).rowcount > 0


def close_other_sessions(user_id: str, keep: Optional[str]) -> int:
    with closing(_connect()) as conn, conn:
        return conn.execute("DELETE FROM sessions WHERE user_id = ? AND id IS NOT ?", (user_id, keep)).rowcount


# --- Chiavi con nome ---

def create_key(user_id: str, name: str) -> Tuple[Dict[str, Any], str]:
    """La chiave nuova e il suo valore, che da qui in poi non si può più leggere."""
    value, row = f"hla_{secrets.token_urlsafe(32)}", {"id": uuid.uuid4().hex, "name": name, "created_at": _iso(_now()),
                                                      "last_used_at": None}
    try:
        with closing(_connect()) as conn, conn:
            conn.execute("INSERT INTO access_keys VALUES (?, ?, ?, ?, ?, NULL)",
                         (row["id"], user_id, name, _digest(value), row["created_at"]))
    except sqlite3.IntegrityError:
        raise Exists from None
    return row, value


def key_user(value: str) -> Optional[User]:
    now = _now()
    with closing(_connect()) as conn, conn:
        row = conn.execute("SELECT id, user_id, last_used_at FROM access_keys WHERE key_hash = ?", (_digest(value),)).fetchone()
        if row is None:
            return None
        if not row["last_used_at"] or row["last_used_at"] <= _iso(now - _TOUCH_EVERY):
            conn.execute("UPDATE access_keys SET last_used_at = ? WHERE id = ?", (_iso(now), row["id"]))
        return _user(conn.execute("SELECT * FROM users WHERE id = ?", (row["user_id"],)).fetchone())


def list_keys(user_id: str) -> List[Dict[str, Any]]:
    with closing(_connect()) as conn:
        return [dict(row) for row in conn.execute("SELECT id, name, created_at, last_used_at FROM access_keys "
                                                  "WHERE user_id = ? ORDER BY created_at, rowid", (user_id,))]


def delete_key(user_id: str, key_id: str) -> bool:
    with closing(_connect()) as conn, conn:
        return conn.execute("DELETE FROM access_keys WHERE user_id = ? AND id = ?", (user_id, key_id)).rowcount > 0
