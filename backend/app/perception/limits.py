"""Che cosa si accetta di ciò che arriva: l'ora, vicina a quella del server, e quanto. Oltre un limite di quantità il
gruppo si rifiuta intero, e non se ne salva nulla.

Il ritmo si conta sull'ora di arrivo, non su `at`, e sta in memoria. Chi chiama `admit` tiene `store.LOCK`: controllo e
scrittura vanno insieme, anche con più richieste insieme."""
import math
import sqlite3
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from typing import Deque, Dict, Optional, Sequence, Tuple

from app.perception.contract import Observation

# `at` e `until` stanno intorno all'ora del server: un dispositivo senza rete consegna dopo, un orologio sbagliato no
MAX_PAST = timedelta(days=7)
MAX_FUTURE = timedelta(minutes=5)
MAX_SPAN = timedelta(hours=24)  # da `at` a `until`

# Osservazioni nuove accettate in un minuto: un dispositivo, o la chiave dell'API (un mittente solo, per tutte le sue fonti)
DEVICE_PER_MINUTE = 60
API_PER_MINUTE = 600
WINDOW_SECONDS = 60.0
MAX_DEVICE_SOURCES = 16  # `<id>` e `<id>:<nome>`
MAX_WAITING = 2000  # righe in attesa del filtro, di tutti

_clock = time.monotonic
# Per mittente (None: la chiave dell'API): (quando è arrivato, quante)
_received: Dict[Optional[str], Deque[Tuple[float, int]]] = {}


class Refused(Exception):
    def __init__(self, status: int, code: str, message: str, retry_after: Optional[int] = None):
        super().__init__(message)
        self.status, self.code, self.message, self.retry_after = status, code, message, retry_after


def reset() -> None:
    _received.clear()


def _check_sources(conn: sqlite3.Connection, device_id: str, observations: Sequence[Observation]) -> None:
    prefix = f"{device_id}:"
    rows = conn.execute("SELECT source_id FROM sources WHERE source_id = ? OR substr(source_id, 1, ?) = ?",
                        (device_id, len(prefix), prefix))
    known = {row[0] for row in rows}
    new = {o.source_id for o in observations} - known
    if new and len(known) + len(new) > MAX_DEVICE_SOURCES:
        raise Refused(409, "too_many_sources", f"Questo dispositivo ha già il massimo di fonti ({MAX_DEVICE_SOURCES}).")


def _count_rate(sender: Optional[str], amount: int) -> None:
    """Segna `amount` osservazioni arrivate adesso, o rifiuta dicendo tra quanto ci stanno."""
    limit = API_PER_MINUTE if sender is None else DEVICE_PER_MINUTE
    now = _clock()
    entries = _received.setdefault(sender, deque())
    while entries and now - entries[0][0] >= WINDOW_SECONDS:
        entries.popleft()
    free = limit - sum(n for _, n in entries)
    if amount <= free:
        entries.append((now, amount))
        return
    wait = WINDOW_SECONDS
    for arrived, n in entries:
        free += n
        if amount <= free:
            wait = arrived + WINDOW_SECONDS - now
            break
    raise Refused(429, "too_many_observations", f"Troppe osservazioni: al massimo {limit} al minuto.",
                  max(1, math.ceil(wait)))


def room(conn: sqlite3.Connection, amount: int = 1) -> bool:
    """Se nella coda del filtro ci stanno ancora `amount` osservazioni."""
    return conn.execute("SELECT COUNT(*) FROM observations WHERE state = 'pending'").fetchone()[0] + amount <= MAX_WAITING


def admit(conn: sqlite3.Connection, device_id: Optional[str], observations: Sequence[Observation]) -> None:
    """`observations`: quelle del gruppo mai ricevute. Refused se non ci stanno; altrimenti contano nel ritmo di chi le
    manda (`device_id` None: la chiave dell'API)."""
    if not observations:
        return
    if device_id is not None:
        _check_sources(conn, device_id, observations)
    if not room(conn, len(observations)):
        raise Refused(503, "queue_full", "Troppe osservazioni in attesa: riprova più tardi.")
    _count_rate(device_id, len(observations))


def timely(observation: Observation, now: datetime) -> bool:
    """Se `at` e `until` stanno nella finestra intorno a `now`. Solo confronti: con qualunque data non va mai oltre il
    calendario."""
    end = observation.until or observation.at
    return now - MAX_PAST <= observation.at and end <= now + MAX_FUTURE and end - observation.at <= MAX_SPAN


def in_utc(observation: Observation) -> Observation:
    """Gli istanti in UTC. Solo per ciò che è `timely`: una data agli estremi del calendario non si converte."""
    until = observation.until
    return observation.model_copy(update={"at": observation.at.astimezone(timezone.utc),
                                          "until": until.astimezone(timezone.utc) if until else None})
