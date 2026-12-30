"""Utenti, sessioni e chiavi con nome, in `users.db`. Di sessioni e chiavi si salva solo l'impronta: il valore lo vede una
volta chi lo riceve. Un'altra copia del processo (`python -m app.users`) può cambiare questi dati: si rileggono sempre."""
import hashlib
import json
import secrets
import sqlite3
import uuid
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from types import MappingProxyType
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Set, Tuple

from app.core.config import settings
from app.core.sqlite_utils import ensure_columns
from app.users import chats, passwords, roles

SESSION_IDLE = timedelta(days=30)
SESSION_MAX = timedelta(days=90)
KNOWN_MAX = timedelta(days=365)
_TOUCH_EVERY = timedelta(minutes=10)  # quanto spesso si aggiorna l'ultimo uso


@dataclass(frozen=True)
class User:
    id: str
    name: str
    created_at: str
    password_changed_at: str
    password_hash: str = field(repr=False)
    role: str = roles.ADMIN.id
    expires_at: Optional[str] = None  # mai per un amministratore; None = non scade
    last_access_at: Optional[str] = None
    game_name: Optional[str] = None  # lo scrive l'amministratore (U6_FIXED_ARGS_CONTRACT)

    def own_role(self) -> roles.Role:
        """Il suo ruolo, con gli strumenti che può usare lui."""
        return roles.role_of(self.role).of(self.game_name)

    def expired(self) -> bool:
        if roles.role_of(self.role) is roles.ADMIN or self.expires_at is None:
            return False
        return self.expires_at <= _iso(_now())


class Exists(Exception):
    """C'è già un utente (alla creazione del primo, o con quel nome), o una chiave con quel nome."""


class NameTaken(Exception):
    """Il nome di gioco è già di un altro utente."""


class NotAllowed(Exception):
    """Il ruolo dell'utente non lo consente."""


# Chi tiene qualcosa per sessione (la conversazione di un ospite) viene avvisato quando una sessione si cancella
_listeners: List[Callable[[List[str]], None]] = []


def on_sessions_closed(listener: Callable[[List[str]], None]) -> None:
    _listeners.append(listener)


def _closed(session_ids: List[str]) -> None:
    if session_ids:
        for listener in _listeners:
            listener(session_ids)


def _delete_sessions(conn: sqlite3.Connection, where: str, params: Tuple[Any, ...]) -> List[str]:
    """Gli id cancellati: chi chiama li passa a `_closed` dopo il commit."""
    return [row["id"] for row in conn.execute(f"DELETE FROM sessions WHERE {where} RETURNING id", params).fetchall()]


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
                password_changed_at TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'admin',
                expires_at TEXT,
                last_access_at TEXT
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
            CREATE TABLE IF NOT EXISTS known_browsers (
                token_hash TEXT PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS roles (
                id TEXT PRIMARY KEY,
                label TEXT NOT NULL UNIQUE COLLATE NOCASE,
                spec_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS user_requests (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                chat_id TEXT,
                tool TEXT NOT NULL,
                arguments_json TEXT NOT NULL,
                label TEXT NOT NULL,
                status TEXT NOT NULL,
                outcome TEXT,
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                decided_at TEXT
            );
            CREATE TABLE IF NOT EXISTS telegram_links (
                telegram_id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
                chat_id TEXT,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS telegram_codes (
                user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
                code_hash TEXT NOT NULL,
                expires_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS guest_turns (
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                day TEXT NOT NULL,
                used INTEGER NOT NULL,
                PRIMARY KEY (user_id, day)
            );
        """)
        # Gli utenti creati prima dei ruoli sono l'amministratore
        ensure_columns(conn, "users", {"role": "TEXT NOT NULL DEFAULT 'admin'", "expires_at": "TEXT", "last_access_at": "TEXT",
                                       "game_name": "TEXT"})
        # `game_name` nasce qui anche in un database nuovo: SQLite non aggiunge una colonna con il suo vincolo
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS users_game_name ON users (game_name COLLATE NOCASE)")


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
    """Si entra solo con un accesso: esiste almeno un utente, o lo vuole `LOGIN_REQUIRED` (che sta fuori dai dati, e quindi
    vale anche se `users.db` si perde o torna da una copia di prima)."""
    return settings.login_required or not empty()


def empty() -> bool:
    with closing(_connect()) as conn:
        return conn.execute("SELECT 1 FROM users LIMIT 1").fetchone() is None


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


def by_id(user_id: str) -> Optional[User]:
    with closing(_connect()) as conn:
        return _user(conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone())


def create_guest(name: str, password: str, expires_in_days: Optional[int], role: str = roles.GUEST.id,
                 game_name: Optional[str] = None) -> User:
    """Un utente oltre al primo, mai amministratore. `Exists` se il nome c'è già, `NameTaken` se è di un altro quello di gioco."""
    if roles.role_of(role) is roles.ADMIN:
        raise NotAllowed
    now = _now()
    user = User(uuid.uuid4().hex, name, _iso(now), _iso(now), passwords.hash_password(password), role=role,
                expires_at=_iso(now + timedelta(days=expires_in_days)) if expires_in_days else None, game_name=game_name)
    try:
        with closing(_connect()) as conn, conn:
            conn.execute("INSERT INTO users (id, name, password_hash, created_at, password_changed_at, role, expires_at, game_name) "
                         "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                         (user.id, name, user.password_hash, user.created_at, user.password_changed_at, user.role,
                          user.expires_at, game_name))
    except sqlite3.IntegrityError as e:
        raise (NameTaken if "game_name" in str(e) else Exists) from None
    return user


def set_game_name(user_id: str, game_name: Optional[str]) -> None:
    try:
        with closing(_connect()) as conn, conn:
            conn.execute("UPDATE users SET game_name = ? WHERE id = ?", (game_name, user_id))
    except sqlite3.IntegrityError:
        raise NameTaken from None


def list_users() -> List[User]:
    with closing(_connect()) as conn:
        return [_user(row) for row in conn.execute("SELECT * FROM users ORDER BY created_at, rowid")]


def delete_guest(user_id: str) -> bool:
    """Toglie un ospite con le sue sessioni. Un amministratore non si toglie da qui."""
    with closing(_connect()) as conn, conn:
        if conn.execute("SELECT 1 FROM users WHERE id = ? AND role IS NOT ?", (user_id, roles.ADMIN.id)).fetchone() is None:
            return False
        closed = _delete_sessions(conn, "user_id = ?", (user_id,)) + _unlink(conn, "user_id = ?", (user_id,))
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
    _closed(closed)
    chats.forget_user(user_id)
    return True


# --- Ruoli creati dalla Web UI (U4_ROLES_CONTRACT, 1) ---

_FLAGS = ("telegram", "alongside")
_SPEC = ("turns_per_day", "turn_seconds", "max_input_chars", "max_answer_tokens", "keep_days")


def _role(row: Optional[sqlite3.Row]) -> Optional[roles.Role]:
    if row is None:
        return None
    spec = json.loads(row["spec_json"])
    tools = {str(k): (roles.FREE if v == roles.FREE else roles.ASK) for k, v in (spec.get("tools") or {}).items()}
    return roles.Role(row["id"], row["label"], tools=MappingProxyType(tools), **{k: int(spec[k]) for k in _SPEC},
                      **{k: spec.get(k) is True for k in _FLAGS},
                      fixed=MappingProxyType({str(k): str(v) for k, v in (spec.get("fixed") or {}).items() if k in tools}))


def saved_role(role_id: str) -> Optional[roles.Role]:
    with closing(_connect()) as conn:
        return _role(conn.execute("SELECT * FROM roles WHERE id = ?", (role_id,)).fetchone())


def saved_roles() -> List[roles.Role]:
    with closing(_connect()) as conn:
        return [_role(row) for row in conn.execute("SELECT * FROM roles ORDER BY created_at, rowid")]


def role_of_user(user_id: str) -> Optional[roles.Role]:
    user = by_id(user_id)
    return None if user is None or user.expired() else user.own_role()


def save_role(role_id: Optional[str], label: str, spec: Mapping[str, Any]) -> Optional[roles.Role]:
    """Un ruolo nuovo (`role_id` None) o quello che c'era; None se non c'è più. `Exists` se il nome è di un altro."""
    if label.casefold() in (roles.ADMIN.label.casefold(), roles.GUEST.label.casefold()):
        raise Exists
    text = json.dumps({"tools": dict(spec["tools"]), "fixed": dict(spec.get("fixed") or {}), **{k: int(spec[k]) for k in _SPEC},
                       **{k: spec.get(k) is True for k in _FLAGS}}, ensure_ascii=False)
    try:
        with closing(_connect()) as conn, conn:
            if role_id is None:
                role_id = f"r_{uuid.uuid4().hex[:12]}"
                conn.execute("INSERT INTO roles (id, label, spec_json, created_at) VALUES (?, ?, ?, ?)",
                             (role_id, label, text, _iso(_now())))
            elif not conn.execute("UPDATE roles SET label = ?, spec_json = ? WHERE id = ?", (label, text, role_id)).rowcount:
                return None
    except sqlite3.IntegrityError:
        raise Exists from None
    _drop_links()
    return saved_role(role_id)


def delete_role(role_id: str) -> Optional[bool]:
    """False se qualcuno lo usa, None se non c'è. Controllo e cancellazione sono la stessa istruzione."""
    with closing(_connect()) as conn, conn:
        if conn.execute("DELETE FROM roles WHERE id = ? AND NOT EXISTS (SELECT 1 FROM users WHERE role = ?)",
                        (role_id, role_id)).rowcount:
            return True
        return False if conn.execute("SELECT 1 FROM roles WHERE id = ?", (role_id,)).fetchone() else None


def set_role(user_id: str, role_id: str) -> None:
    """Mai da o verso `admin`: chi chiama l'ha già rifiutato, qui la riga di un amministratore non cambia comunque."""
    if roles.role_of(role_id) is roles.ADMIN:
        raise NotAllowed
    with closing(_connect()) as conn, conn:
        conn.execute("UPDATE users SET role = ? WHERE id = ? AND role IS NOT ?", (role_id, user_id, roles.ADMIN.id))
    _drop_links()


def sweep_chats() -> None:
    """Le conversazioni oltre il tempo del ruolo, anche di chi non torna, e i file di chi non c'è più."""
    users = {user.id: user for user in list_users()}
    for user_id in chats.users_with_files():
        user = users.get(user_id)
        if user is None:
            chats.forget_user(user_id)
        else:
            chats.purge(user_id, roles.role_of(user.role).keep_days)


# --- Il Telegram di un utente (U5_TELEGRAM_CONTRACT, 2) ---

LINK_CODE_LASTS = timedelta(minutes=10)


def telegram_seat(telegram_id: str) -> str:
    """Ciò che per il browser è la sessione: da qui nasce la conversazione in memoria."""
    return f"tg{telegram_id}"


def _unlink(conn: sqlite3.Connection, where: str, params: Tuple[Any, ...]) -> List[str]:
    """I posti che si chiudono: chi chiama li passa a `_closed` dopo il commit."""
    rows = conn.execute(f"DELETE FROM telegram_links WHERE {where} RETURNING telegram_id", params).fetchall()
    return [telegram_seat(row["telegram_id"]) for row in rows]


def new_link_code(user_id: str) -> Tuple[str, str]:
    """Il codice, che si vede solo ora, e la sua scadenza. Quello di prima non vale più."""
    code, until = secrets.token_urlsafe(16), _iso(_now() + LINK_CODE_LASTS)
    with closing(_connect()) as conn, conn:
        conn.execute("INSERT OR REPLACE INTO telegram_codes (user_id, code_hash, expires_at) VALUES (?, ?, ?)",
                     (user_id, _digest(code), until))
    return code, until


def redeem_link_code(code: str, telegram_id: str) -> Optional[User]:
    """Collega questo Telegram a chi ha chiesto il codice, che da qui non vale più. Se era già di un altro utente non si
    sposta: chi preme il link di un altro finirebbe a scrivere nelle sue conversazioni. Il Telegram di prima dell'utente
    si scollega."""
    with closing(_connect()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        now = conn.execute("SELECT u.* FROM users u JOIN telegram_links l ON l.user_id = u.id WHERE l.telegram_id = ?", (telegram_id,)).fetchone()
        asked = conn.execute("SELECT user_id FROM telegram_codes WHERE code_hash = ?", (_digest(code),)).fetchone()
        if asked is None or (now is not None and now["id"] != asked["user_id"] and _may_use_telegram(_user(now))):
            return None
        row = conn.execute("DELETE FROM telegram_codes WHERE code_hash = ? RETURNING user_id, expires_at", (_digest(code),)).fetchone()
        if row is None or row["expires_at"] <= _iso(_now()):
            return None
        user = _user(conn.execute("SELECT * FROM users WHERE id = ?", (row["user_id"],)).fetchone())
        if not _may_use_telegram(user):
            return None
        closed = _unlink(conn, "telegram_id = ? OR user_id = ?", (telegram_id, user.id))
        conn.execute("INSERT INTO telegram_links (telegram_id, user_id, created_at) VALUES (?, ?, ?)", (telegram_id, user.id, _iso(_now())))
    _closed(closed)
    return user


def _may_use_telegram(user: Optional[User]) -> bool:
    return user is not None and not user.expired() and roles.role_of(user.role).telegram


def telegram_user(telegram_id: str) -> Optional[User]:
    """Di chi è questo Telegram, se adesso può usarlo."""
    with closing(_connect()) as conn:
        user = _user(conn.execute("SELECT u.* FROM users u JOIN telegram_links l ON l.user_id = u.id WHERE l.telegram_id = ?",
                                  (telegram_id,)).fetchone())
    return user if _may_use_telegram(user) else None


def telegram_of(user_id: str) -> Optional[str]:
    """Il Telegram collegato a un utente, se adesso può usarlo."""
    with closing(_connect()) as conn:
        row = conn.execute("SELECT telegram_id FROM telegram_links WHERE user_id = ?", (user_id,)).fetchone()
    return row["telegram_id"] if row and _may_use_telegram(by_id(user_id)) else None


def _drop_links() -> None:
    """Un ruolo è cambiato: chi non può più usare Telegram perde il collegamento, che non torna da solo se il permesso torna."""
    for user_id in telegram_linked():
        if not _may_use_telegram(by_id(user_id)):
            unlink_telegram(user_id)


def unlink_admins(telegram_ids: Iterable[int]) -> None:
    """Gli utenti ammessi del bot non sono il Telegram di nessun utente, nemmeno se lo erano prima di essere ammessi."""
    with closing(_connect()) as conn, conn:
        closed = [seat for one in telegram_ids for seat in _unlink(conn, "telegram_id = ?", (str(one),))]
    _closed(closed)


def telegram_linked() -> Set[str]:
    """Gli utenti con un Telegram collegato."""
    with closing(_connect()) as conn:
        return {row["user_id"] for row in conn.execute("SELECT user_id FROM telegram_links")}


def unlink_telegram(user_id: str) -> None:
    with closing(_connect()) as conn, conn:
        conn.execute("DELETE FROM telegram_codes WHERE user_id = ?", (user_id,))
        closed = _unlink(conn, "user_id = ?", (user_id,))
    _closed(closed)


def telegram_chat(telegram_id: str) -> Optional[str]:
    """La conversazione salvata in cui si sta parlando da Telegram."""
    with closing(_connect()) as conn:
        row = conn.execute("SELECT chat_id FROM telegram_links WHERE telegram_id = ?", (telegram_id,)).fetchone()
    return row["chat_id"] if row else None


def set_telegram_chat(telegram_id: str, chat_id: Optional[str]) -> None:
    with closing(_connect()) as conn, conn:
        conn.execute("UPDATE telegram_links SET chat_id = ? WHERE telegram_id = ?", (chat_id, telegram_id))


roles.read_with(saved_role, role_of_user)


# --- Turni degli ospiti ---

def _today() -> str:
    return datetime.now().date().isoformat()  # il giorno di dove gira il server, come le ore che si leggono


def take_turn(user_id: str, limit: int) -> bool:
    """Conta un turno di oggi, se ce n'è ancora. Controllo e scrittura sono la stessa istruzione."""
    with closing(_connect()) as conn, conn:
        conn.execute("DELETE FROM guest_turns WHERE day < ?", (_today(),))
        return limit > 0 and conn.execute(
            "INSERT INTO guest_turns (user_id, day, used) VALUES (?, ?, 1) "
            "ON CONFLICT (user_id, day) DO UPDATE SET used = used + 1 WHERE used < ?",
            (user_id, _today(), limit)).rowcount > 0


def turns_used(user_id: str) -> int:
    with closing(_connect()) as conn:
        row = conn.execute("SELECT used FROM guest_turns WHERE user_id = ? AND day = ?", (user_id, _today())).fetchone()
        return row["used"] if row else 0


def set_password(user_id: str, password: str, *, revoke_keys: bool = False) -> None:
    """La password nuova chiude tutte le sessioni, scollega Telegram e fa dimenticare i browser conosciuti; con `revoke_keys` toglie anche le
    chiavi con nome."""
    with closing(_connect()) as conn, conn:
        conn.execute("UPDATE users SET password_hash = ?, password_changed_at = ? WHERE id = ?",
                     (passwords.hash_password(password), _now().isoformat(), user_id))
        closed = _delete_sessions(conn, "user_id = ?", (user_id,)) + _unlink(conn, "user_id = ?", (user_id,))
        for table in ("known_browsers", "telegram_codes", *(["access_keys"] if revoke_keys else [])):
            conn.execute(f"DELETE FROM {table} WHERE user_id = ?", (user_id,))
    _closed(closed)


# --- Browser da cui si è già entrati ---

def remember_browser(user_id: str) -> str:
    """Il valore del cookie di un browser che conosce la password. Non fa entrare: dà solo un conto a parte agli errori."""
    token, now = secrets.token_urlsafe(32), _now()
    with closing(_connect()) as conn, conn:
        conn.execute("DELETE FROM known_browsers WHERE created_at <= ?", (_iso(now - KNOWN_MAX),))
        conn.execute("INSERT INTO known_browsers VALUES (?, ?, ?)", (_digest(token), user_id, _iso(now)))
    return token


def knows_browser(user_id: str, token: str) -> bool:
    with closing(_connect()) as conn:
        return conn.execute("SELECT 1 FROM known_browsers WHERE token_hash = ? AND user_id = ? AND created_at > ?",
                            (_digest(token), user_id, _iso(_now() - KNOWN_MAX))).fetchone() is not None


# --- Sessioni ---

def open_session(user_id: str, client: str) -> str:
    """Il valore del cookie. Le sessioni scadute, di chiunque, si cancellano qui."""
    token, now = secrets.token_urlsafe(32), _now()
    with closing(_connect()) as conn, conn:
        closed = _delete_sessions(conn, "last_used_at <= ? OR created_at <= ?",
                                  (_iso(now - SESSION_IDLE), _iso(now - SESSION_MAX)))
        conn.execute("INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?)",
                     (uuid.uuid4().hex, user_id, _digest(token), client, _iso(now), _iso(now)))
        conn.execute("UPDATE users SET last_access_at = ? WHERE id = ?", (_iso(now), user_id))
    _closed(closed)
    return token


def _expired_away(conn: sqlite3.Connection, user: User) -> List[str]:
    """Un utente scaduto perde tutte le sessioni, anche quelle aperte."""
    return _delete_sessions(conn, "user_id = ?", (user.id,))


def session_user(token: str) -> Optional[Tuple[User, str]]:
    """L'utente e l'id della sessione aperta con questo cookie, o None."""
    now = _now()
    closed: List[str] = []
    with closing(_connect()) as conn, conn:
        row = conn.execute("SELECT id, user_id, last_used_at FROM sessions WHERE token_hash = ? AND last_used_at > ? "
                           "AND created_at > ?", (_digest(token), _iso(now - SESSION_IDLE), _iso(now - SESSION_MAX))).fetchone()
        if row is None:
            return None
        user = _user(conn.execute("SELECT * FROM users WHERE id = ?", (row["user_id"],)).fetchone())
        if user and user.expired():
            closed, user = _expired_away(conn, user), None
        elif row["last_used_at"] <= _iso(now - _TOUCH_EVERY):
            conn.execute("UPDATE sessions SET last_used_at = ? WHERE id = ?", (_iso(now), row["id"]))
            conn.execute("UPDATE users SET last_access_at = ? WHERE id = ?", (_iso(now), row["user_id"]))
    _closed(closed)
    return (user, row["id"]) if user else None


def session_open(session_id: str) -> bool:
    now = _now()
    closed: List[str] = []
    with closing(_connect()) as conn, conn:
        row = conn.execute("SELECT user_id FROM sessions WHERE id = ? AND last_used_at > ? AND created_at > ?",
                           (session_id, _iso(now - SESSION_IDLE), _iso(now - SESSION_MAX))).fetchone()
        user = _user(conn.execute("SELECT * FROM users WHERE id = ?", (row["user_id"],)).fetchone()) if row else None
        if user and user.expired():
            closed, user = _expired_away(conn, user), None
    _closed(closed)
    return user is not None


def list_sessions(user_id: str) -> List[Dict[str, Any]]:
    now = _now()
    with closing(_connect()) as conn:
        return [dict(row) for row in conn.execute(
            "SELECT id, client, created_at, last_used_at FROM sessions WHERE user_id = ? AND last_used_at > ? "
            "AND created_at > ? ORDER BY last_used_at DESC, rowid DESC",
            (user_id, _iso(now - SESSION_IDLE), _iso(now - SESSION_MAX)))]


def close_session(user_id: str, session_id: str) -> bool:
    with closing(_connect()) as conn, conn:
        closed = _delete_sessions(conn, "user_id = ? AND id = ?", (user_id, session_id))
    _closed(closed)
    return bool(closed)


def close_other_sessions(user_id: str, keep: Optional[str]) -> int:
    with closing(_connect()) as conn, conn:
        closed = _delete_sessions(conn, "user_id = ? AND id IS NOT ?", (user_id, keep))
    _closed(closed)
    return len(closed)


# --- Chiavi con nome ---

def create_key(user_id: str, name: str) -> Tuple[Dict[str, Any], str]:
    """La chiave nuova e il suo valore, che da qui in poi non si può più leggere. `NotAllowed` per un ospite: una chiave
    vale come l'accesso di uno script, che un ospite non ha."""
    user = by_id(user_id)
    if user is None or roles.role_of(user.role) is not roles.ADMIN:
        raise NotAllowed
    value, row = f"hla_{secrets.token_urlsafe(32)}", {"id": uuid.uuid4().hex, "name": name, "created_at": _iso(_now()),
                                                      "last_used_at": None}
    try:
        with closing(_connect()) as conn, conn:
            conn.execute("INSERT INTO access_keys VALUES (?, ?, ?, ?, ?, NULL)",
                         (row["id"], user_id, name, _digest(value), row["created_at"]))
    except sqlite3.IntegrityError:
        raise Exists from None
    return row, value


def key_user(value: str) -> Optional[Tuple[User, str]]:
    """L'utente e l'id della chiave, o None."""
    now = _now()
    with closing(_connect()) as conn, conn:
        row = conn.execute("SELECT id, user_id, last_used_at FROM access_keys WHERE key_hash = ?", (_digest(value),)).fetchone()
        if row is None:
            return None
        if not row["last_used_at"] or row["last_used_at"] <= _iso(now - _TOUCH_EVERY):
            conn.execute("UPDATE access_keys SET last_used_at = ? WHERE id = ?", (_iso(now), row["id"]))
        user = _user(conn.execute("SELECT * FROM users WHERE id = ?", (row["user_id"],)).fetchone())
        # Anche se una riga ci fosse (un ruolo cambiato a mano), la chiave di un ospite non vale
        return (user, row["id"]) if user and roles.role_of(user.role) is roles.ADMIN else None


def key_exists(key_id: str) -> bool:
    with closing(_connect()) as conn:
        return conn.execute("SELECT 1 FROM access_keys WHERE id = ?", (key_id,)).fetchone() is not None


def list_keys(user_id: str) -> List[Dict[str, Any]]:
    with closing(_connect()) as conn:
        return [dict(row) for row in conn.execute("SELECT id, name, created_at, last_used_at FROM access_keys "
                                                  "WHERE user_id = ? ORDER BY created_at, rowid", (user_id,))]


def delete_key(user_id: str, key_id: str) -> bool:
    with closing(_connect()) as conn, conn:
        return conn.execute("DELETE FROM access_keys WHERE user_id = ? AND id = ?", (user_id, key_id)).rowcount > 0
