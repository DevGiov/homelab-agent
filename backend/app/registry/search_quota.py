"""Contatore mensile e limite di velocità dei provider di ricerca a pagamento (Brave).

- **Contatore** in `mcp.db`, tabella `search_usage (provider, month, requests)`; il mese è `YYYY-MM` in UTC, quindi il
  primo del mese si riparte da zero senza fare nulla. Si incrementa per ogni chiamata HTTP che si sta per fare.
- **Budget**: prima di una chiamata `reserve` controlla che `(richieste + 1) * prezzo / 1000` non superi il budget; se
  lo supera non incrementa e dice di no. Controllo e incremento stanno sotto lo stesso lock.
- **Limite di velocità** (`RateLimiter`): ogni chiamata prenota uno slot a distanza di `1 / richieste_al_secondo` dal
  precedente e aspetta il suo turno, anche da più thread.
"""
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterator, Optional

from app.core.config import settings

_LOCK = threading.Lock()


def month_key(now: Optional[datetime] = None) -> str:
    """Il mese del contatore: `YYYY-MM` in UTC."""
    return (now or datetime.now(timezone.utc)).astimezone(timezone.utc).strftime("%Y-%m")


@contextmanager
def _connect() -> Iterator[sqlite3.Connection]:
    path = Path(settings.mcp_db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS search_usage ("
                     " provider TEXT NOT NULL, month TEXT NOT NULL, requests INTEGER NOT NULL DEFAULT 0,"
                     " PRIMARY KEY (provider, month))")
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    with _connect():
        pass


def requests_this_month(provider: str, now: Optional[datetime] = None) -> int:
    with _connect() as conn:
        row = conn.execute("SELECT requests FROM search_usage WHERE provider = ? AND month = ?",
                           (provider, month_key(now))).fetchone()
    return int(row["requests"]) if row else 0


def spend_usd(requests: int, price_per_1000_usd: float) -> float:
    return round(requests * price_per_1000_usd / 1000.0, 4)


def within_budget(requests_after: int, price_per_1000_usd: float, budget_usd: float) -> bool:
    """Vero se `requests_after` richieste nel mese non superano il budget (con un epsilon per i decimali)."""
    return requests_after * price_per_1000_usd / 1000.0 <= budget_usd + 1e-9


def reserve(provider: str, price_per_1000_usd: float, budget_usd: float, now: Optional[datetime] = None) -> Optional[int]:
    """Conta la prossima richiesta se sta nel budget: il nuovo totale del mese; None (senza contare) se lo supera."""
    month = month_key(now)
    with _LOCK, _connect() as conn:
        row = conn.execute("SELECT requests FROM search_usage WHERE provider = ? AND month = ?", (provider, month)).fetchone()
        count = int(row["requests"]) if row else 0
        if not within_budget(count + 1, price_per_1000_usd, budget_usd):
            return None
        conn.execute("INSERT INTO search_usage (provider, month, requests) VALUES (?, ?, 1)"
                     " ON CONFLICT(provider, month) DO UPDATE SET requests = requests + 1", (provider, month))
        return count + 1


class RateLimiter:
    """Al più `per_second` chiamate al secondo, in qualunque thread: ognuna prenota il primo slot libero e aspetta."""

    def __init__(self, clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep):
        self._clock, self._sleep = clock, sleep
        self._lock = threading.Lock()
        self._next = 0.0

    def wait(self, per_second: float) -> float:
        """Aspetta il proprio turno; i secondi attesi."""
        interval = 1.0 / max(per_second, 0.01)
        with self._lock:
            now = self._clock()
            slot = max(now, self._next)
            self._next = slot + interval
        delay = slot - now
        if delay > 0:
            self._sleep(delay)
        return max(delay, 0.0)


limiter = RateLimiter()
