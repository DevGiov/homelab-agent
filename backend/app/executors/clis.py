"""Le CLI degli agenti esterni (docs/tasks/T7_1_CONTRACT.md, 3.1). L'elenco è quello del runner (`GET /info`, nell'ordine
della sua configurazione), con una copia in `tasks.db` per quando non risponde e per i nomi dei task vecchi: è l'unico
modulo che lo dà agli altri.

L'elenco si legge dalla memoria (o dalla copia) senza rete. Si rilegge dal runner solo se è vecchio: `current()` aspetta
la risposta (un atto dell'utente), `peek()` no (lo schema di un tool, costruito a ogni messaggio).

`local` (il modello è in casa: la CLI può ricevere dati privati) viene solo dalla configurazione del runner, mai dal
modello né dal corpo di una richiesta.
"""
import json
import logging
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from app.core.config import settings
from app.executors import client
from app.executors import config as executors_config

logger = logging.getLogger("executors")

ID = re.compile(r"^[a-z][a-z0-9-]{0,30}$")
MAX_NAME = 40
# Per quanto vale un elenco appena letto, e dopo quanto si riprova un runner che non ha risposto
TTL_SECONDS = 60.0
RETRY_SECONDS = 15.0


@dataclass(frozen=True)
class Cli:
    id: str
    name: str
    commands: bool = False  # gira nell'area protetta e può eseguire comandi
    resume: bool = False
    local: bool = False  # il modello è in casa
    available: bool = True


_lock = threading.Lock()
_listed: Optional[List[Cli]] = None
_fetched_at = -TTL_SECONDS
_failed_at = -RETRY_SECONDS
_refreshing = False
# Cambia a ogni `reset`: una lettura partita prima non scrive più niente
_generation = 0


@contextmanager
def _connect() -> Iterator[sqlite3.Connection]:
    path = Path(settings.tasks_db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    with _connect() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS executor_clis (id TEXT PRIMARY KEY, position INTEGER NOT NULL,"
                     " data_json TEXT NOT NULL, listed INTEGER NOT NULL)")


def _parse(value: Any) -> Optional[Cli]:
    """Una voce di `/info`; None se non ha un id valido."""
    if not isinstance(value, dict) or not isinstance(value.get("id"), str) or not ID.match(value["id"]):
        return None
    name = value.get("name")
    name = " ".join(name.split())[:MAX_NAME] if isinstance(name, str) else ""
    return Cli(value["id"], name or value["id"], commands=value.get("commands") is True,
               resume=value.get("resume") is True, local=value.get("local") is True,
               available=value.get("available") is not False)


def _stored(where: str = "", params: tuple = ()) -> List[Cli]:
    try:
        with _connect() as conn:
            rows = conn.execute(f"SELECT data_json FROM executor_clis {where} ORDER BY position", params).fetchall()
    except sqlite3.OperationalError:  # tabella non ancora creata (init_db all'avvio)
        return []
    return [cli for cli in (_parse(json.loads(row["data_json"])) for row in rows) if cli]


def remember(info: Dict[str, Any]) -> None:
    """L'elenco di una risposta di `/info`: in memoria e nella copia. Le CLI sparite restano per i nomi."""
    global _listed, _fetched_at
    values = info.get("clis") if isinstance(info, dict) else None
    if not isinstance(values, list):
        return
    found: Dict[str, Cli] = {}
    for value in values:
        cli = _parse(value)
        if cli:
            found.setdefault(cli.id, cli)
    listed = list(found.values())
    with _lock:
        changed = listed != _listed
        _listed, _fetched_at = listed, time.monotonic()
        if not changed:
            return
        try:
            with _connect() as conn:
                conn.execute("UPDATE executor_clis SET listed = 0")
                for position, cli in enumerate(listed):
                    conn.execute("INSERT INTO executor_clis (id, position, data_json, listed) VALUES (?, ?, ?, 1)"
                                 " ON CONFLICT(id) DO UPDATE SET position = excluded.position,"
                                 " data_json = excluded.data_json, listed = 1",
                                 (cli.id, position, json.dumps(asdict(cli), ensure_ascii=False)))
        except sqlite3.Error as e:
            logger.warning(f"Copia dell'elenco delle CLI non salvata: {type(e).__name__}")


def listed() -> List[Cli]:
    """L'ultimo elenco conosciuto (memoria, altrimenti la copia): senza rete."""
    global _listed
    with _lock:
        if _listed is None:
            _listed = _stored("WHERE listed = 1")
        return list(_listed)


def refresh(timeout: float = client.INFO_TIMEOUT) -> bool:
    """Legge l'elenco dal runner adesso: falso se non risponde (o non è configurato)."""
    global _failed_at
    generation = _generation
    try:
        info = client.from_settings().info(timeout=timeout)
    except Exception as e:
        if not isinstance(e, client.RunnerError):
            logger.warning(f"Elenco delle CLI non letto: {type(e).__name__}")
        if generation == _generation:
            _failed_at = time.monotonic()
        return False
    if generation == _generation:
        remember(info)
    return True


def _stale() -> bool:
    now = time.monotonic()
    return (now - _fetched_at >= TTL_SECONDS and now - _failed_at >= RETRY_SECONDS
            and executors_config.is_ready())


def current() -> List[Cli]:
    """L'elenco, riletto dal runner se è vecchio. Aspetta la risposta: solo per un atto dell'utente."""
    if _stale():
        refresh()
    return listed()


def _refresh_in_background() -> None:
    global _refreshing
    try:
        refresh()
    finally:
        _refreshing = False


def peek() -> List[Cli]:
    """L'elenco senza aspettare nessuno: se è vecchio si rilegge in un thread a parte, per la volta dopo."""
    global _refreshing
    with _lock:
        start = not _refreshing and _stale()
        _refreshing = _refreshing or start
    if start:
        threading.Thread(target=_refresh_in_background, name="executor-clis", daemon=True).start()
    return listed()


def find(cli_id: str) -> Optional[Cli]:
    return next((cli for cli in listed() if cli.id == cli_id), None)


def name(cli_id: str) -> str:
    """Il nome per l'utente, anche di una CLI che il runner non ha più."""
    cli = find(cli_id) or next(iter(_stored("WHERE id = ?", (cli_id,))), None)
    return cli.name if cli else cli_id


def is_local(cli_id: str) -> bool:
    """Il runner la dichiara con il modello in casa. Una CLI sconosciuta no."""
    cli = find(cli_id)
    return bool(cli and cli.local)


def expire() -> None:
    """La prossima lettura torna dal runner (impostazioni cambiate)."""
    global _fetched_at, _failed_at
    _fetched_at, _failed_at = -TTL_SECONDS, -RETRY_SECONDS


def reset() -> None:
    """Dimentica la memoria (non la copia). Solo per i test."""
    global _listed, _generation, _refreshing
    with _lock:
        _listed, _refreshing = None, False
        _generation += 1
    expire()
