"""La posta come fonte (docs/perception/MAIL_CONTRACT.md): ogni messaggio nuovo di una casella accesa diventa un'osservazione
`message`, e fa la strada delle altre.

Si legge in sola lettura (app.integrations.imap). Accendendo una casella si parte da adesso, e `last_uid` avanza solo nella
transazione che salva l'osservazione: ciò che non si è salvato si rilegge al giro dopo. Un giro ha un tetto di tempo, per
casella e in tutto, così una che non risponde non ferma le altre né il lavoratore.

Nei log e nell'errore salvato non entrano credenziali, indirizzi o contenuti."""
import logging
import re
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence

from app.integrations import imap, mail_text
from app.integrations.manager import get_integration_manager
from app.perception import config, limits, store
from app.perception.contract import ID_PATTERN, MAX_ID, Observation

logger = logging.getLogger("perception")

PREFIX = "mail:"  # la fonte di una casella: `mail:<id dell'integrazione>`
MAX_PER_ROUND = 50  # messaggi di una casella in un giro
TEXT_CHARS = 1500
MAX_ATTACHMENT_CHARS = 300
BOX_SECONDS = 60.0
ROUND_SECONDS = 120.0

# Un giro alla volta: il lavoratore e «controlla adesso» non leggono insieme
_ROUND = threading.Lock()

# `receive(conn, observation, now)`: come un'osservazione entra in coda (app.perception.pipeline)
Receive = Callable[[sqlite3.Connection, Observation, datetime], Any]


class Refused(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def _accounts() -> Dict[str, imap.Account]:
    return {a.id: a for a in get_integration_manager().email_accounts()}


def _row(conn: sqlite3.Connection, integration_id: str) -> Dict[str, Any]:
    """La riga della casella; una mai toccata vale spenta, `INBOX`."""
    row = conn.execute("SELECT * FROM mailboxes WHERE integration_id = ?", (integration_id,)).fetchone()
    return dict(row) if row else {"integration_id": integration_id, "enabled": 0, "folder": "INBOX", "include_bulk": 0,
                                  "uidvalidity": None, "last_uid": 0, "checked_at": None, "error": "",
                                  "read_count": 0, "bulk_count": 0, "proposal_count": 0}


def _view(account: imap.Account, row: Mapping[str, Any]) -> Dict[str, Any]:
    return {"integration_id": account.id, "name": account.name, "enabled": bool(row["enabled"]), "folder": row["folder"],
            "include_bulk": bool(row["include_bulk"]), "checked_at": row["checked_at"], "error": row["error"],
            "counts": {"read": row["read_count"], "bulk": row["bulk_count"], "proposals": row["proposal_count"]}}


def boxes() -> List[Dict[str, Any]]:
    """Una per integrazione di tipo email."""
    accounts = _accounts()
    with store.connect() as conn:
        return [_view(account, _row(conn, integration_id)) for integration_id, account in accounts.items()]


def box(integration_id: str) -> Dict[str, Any]:
    account = _accounts().get(integration_id)
    if account is None:
        raise Refused(404, "not_found", "La casella non esiste.")
    with store.connect() as conn:
        return _view(account, _row(conn, integration_id))


def update(integration_id: str, changes: Mapping[str, Any], now: Optional[datetime] = None) -> Dict[str, Any]:
    """`changes`: `enabled`, `folder`, `include_bulk`. Accendendo, o cambiando cartella a una accesa, prima si prova ad
    aprirla (409 `mail_unreachable`) e da lì si parte: la posta di prima non si legge."""
    account = _accounts().get(integration_id)
    if account is None:
        raise Refused(404, "not_found", "La casella non esiste.")
    with store.connect() as conn:
        row = _row(conn, integration_id)
    folder = changes.get("folder", row["folder"]).strip()
    if not imap.valid_folder(folder):
        raise Refused(422, "invalid", f"Il nome della cartella va da 1 a {imap.MAX_FOLDER} caratteri, senza a capo.")
    enabled = bool(changes.get("enabled", row["enabled"]))
    include_bulk = bool(changes.get("include_bulk", row["include_bulk"]))
    moved = folder != row["folder"]
    start = None  # (uidvalidity, last_uid, adesso)
    if enabled and (moved or not row["enabled"]):
        source_id = PREFIX + integration_id
        if len(source_id) > MAX_ID or not re.match(ID_PATTERN, source_id):
            raise Refused(422, "invalid", "L'id di questa integrazione non può essere una fonte: creala di nuovo.")
        try:
            with imap.examine(account, folder, BOX_SECONDS) as opened:
                start = (opened.uidvalidity, opened.last_uid(), store.stamp(now))
        except imap.MailError as e:
            raise Refused(409, "mail_unreachable", str(e)) from None
    with store.LOCK, store.connect() as conn:
        conn.execute("INSERT OR IGNORE INTO mailboxes (integration_id) VALUES (?)", (integration_id,))
        conn.execute("UPDATE mailboxes SET enabled = ?, folder = ?, include_bulk = ? WHERE integration_id = ?",
                     (int(enabled), folder, int(include_bulk), integration_id))
        if start:
            conn.execute("UPDATE mailboxes SET uidvalidity = ?, last_uid = ?, checked_at = ?, error = ''"
                         " WHERE integration_id = ?", (*start, integration_id))
        elif moved:
            conn.execute("UPDATE mailboxes SET uidvalidity = NULL, last_uid = 0, error = '' WHERE integration_id = ?",
                         (integration_id,))
    return box(integration_id)


def reset_position(integration_id: str) -> None:
    """La casella è cambiata (server o utente): al prossimo giro si riparte da adesso."""
    with store.connect() as conn:
        conn.execute("UPDATE mailboxes SET uidvalidity = NULL, last_uid = 0, error = '' WHERE integration_id = ?",
                     (integration_id,))


def forget(integration_id: str) -> None:
    with store.connect() as conn:
        conn.execute("DELETE FROM mailboxes WHERE integration_id = ?", (integration_id,))


def count_proposals(conn: sqlite3.Connection, source_id: str, amount: int) -> None:
    """Le proposte nate da una fonte: conta solo se è una casella."""
    conn.execute("UPDATE mailboxes SET proposal_count = proposal_count + ? WHERE ? = ? || integration_id",
                 (amount, source_id, PREFIX))


def due(now: datetime) -> List[str]:
    """Le caselle accese da leggere adesso, prima quella che aspetta da più tempo."""
    before = store.stamp(now - timedelta(minutes=config.values()["mail_minutes"]))
    with store.connect() as conn:
        rows = conn.execute("SELECT integration_id FROM mailboxes WHERE enabled = 1 AND"
                            " (checked_at IS NULL OR checked_at <= ?) ORDER BY checked_at, integration_id",
                            (before,)).fetchall()
    return [r["integration_id"] for r in rows]


def run(integration_ids: Sequence[str], now: datetime, receive: Receive,
        aborted: Callable[[], bool] = lambda: False) -> None:
    """Un giro su queste caselle. Quelle che non ci stanno nel tetto restano da leggere."""
    with _ROUND:
        accounts = _accounts()
        deadline = time.monotonic() + ROUND_SECONDS
        for integration_id in integration_ids:
            left = deadline - time.monotonic()
            if left <= 0 or aborted():
                return
            account = accounts.get(integration_id)
            if account is None:  # l'integrazione non c'è più
                forget(integration_id)
                continue
            _check(account, now, min(BOX_SECONDS, left), receive, aborted)


def _check(account: imap.Account, now: datetime, seconds: float, receive: Receive,
           aborted: Callable[[], bool]) -> None:
    with store.connect() as conn:
        row = _row(conn, account.id)
    if not row["enabled"]:
        return
    error = ""
    try:
        deadline = time.monotonic() + seconds
        with imap.examine(account, row["folder"], seconds) as folder:
            _read(folder, row, now, receive, lambda: aborted() or time.monotonic() >= deadline)
    except imap.MailError as e:
        error = str(e)
    except Exception as e:
        logger.warning(f"Posta '{account.id}': lettura non riuscita ({type(e).__name__})")
        error = "La lettura non è riuscita."
    if error:
        logger.warning(f"Posta '{account.id}': {error}")
    with store.connect() as conn:
        conn.execute("UPDATE mailboxes SET checked_at = ?, error = ? WHERE integration_id = ?",
                     (store.stamp(now), error, account.id))


def _read(folder: imap.Folder, row: Mapping[str, Any], now: datetime, receive: Receive,
          stop: Callable[[], bool]) -> None:
    if folder.uidvalidity != row["uidvalidity"]:  # gli UID di prima non valgono più: da adesso
        position = folder.last_uid()
        with store.connect() as conn:
            conn.execute("UPDATE mailboxes SET uidvalidity = ?, last_uid = ?"
                         " WHERE integration_id = ? AND folder = ? AND uidvalidity IS ?",
                         (folder.uidvalidity, position, row["integration_id"], row["folder"], row["uidvalidity"]))
        return
    # `n:*` contiene sempre il messaggio più nuovo, anche con un UID più basso di n
    new = [uid for uid in folder.search("UID", f"{row['last_uid'] + 1}:*") if uid > row["last_uid"]]
    for uid in new[:MAX_PER_ROUND]:
        if stop():
            return
        fetched = folder.fetch(uid)
        message = mail_text.read(fetched.raw, TEXT_CHARS) if fetched else None
        observation = _observation(row, uid, message, fetched.received, now) if message else None
        if not _take(row, uid, message, observation, now, receive):
            return


def _observation(row: Mapping[str, Any], uid: int, message: mail_text.Message, received: Optional[datetime],
                 now: datetime) -> Optional[Observation]:
    # La data del messaggio; se manca o è fuori dalla finestra dei limiti quella di arrivo, e se no adesso
    at = next((d for d in (message.date, received)
               if d and now - limits.MAX_PAST <= d <= now + limits.MAX_FUTURE), now)
    data = {"from": message.sender, "subject": message.subject}
    if message.attachments:
        data["attachments"] = ", ".join(message.attachments)[:MAX_ATTACHMENT_CHARS]
    try:
        return Observation(id=f"{row['uidvalidity']}.{uid}", source_id=PREFIX + row["integration_id"],
                           at=at.astimezone(timezone.utc), kind="message", text=" ".join(message.text.split()),
                           data=data)
    except ValueError:
        return None


def _take(row: Mapping[str, Any], uid: int, message: Optional[mail_text.Message], observation: Optional[Observation],
          now: datetime, receive: Receive) -> bool:
    """Salva ciò che è di `uid` e avanza, tutto insieme. False se ci si deve fermare: la casella è cambiata o spenta nel
    frattempo, o la coda è piena."""
    with store.LOCK, store.connect() as conn:
        bulk = message is not None and message.bulk and not row["include_bulk"]
        if observation is not None and not bulk and not limits.room(conn):
            return False
        moved = conn.execute("UPDATE mailboxes SET last_uid = ? WHERE integration_id = ? AND enabled = 1 AND folder = ?"
                             " AND uidvalidity = ? AND last_uid < ?",
                             (uid, row["integration_id"], row["folder"], row["uidvalidity"], uid)).rowcount
        if not moved:
            return False
        if observation is None:
            store.count(conn, "mail_unreadable")
            return True
        column = "bulk_count" if bulk else "read_count"
        conn.execute(f"UPDATE mailboxes SET {column} = {column} + 1 WHERE integration_id = ?", (row["integration_id"],))
        if not bulk:
            receive(conn, observation, now)
    return True
