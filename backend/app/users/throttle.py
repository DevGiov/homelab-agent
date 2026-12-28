"""Quanto aspettare dopo troppe password sbagliate. In memoria: un riavvio lo azzera.

Si conta per nome e non per indirizzo: dietro il proxy tutti hanno lo stesso indirizzo, e quello dichiarato si può inventare.
Chi chiama può aggiungere altro alla chiave, per dare un conto a parte a un browser che era già entrato."""
import threading
import time
from collections import OrderedDict
from typing import Tuple

FREE = 5
FIRST_WAIT_S = 30
MAX_WAIT_S = 15 * 60
_FORGET_S = 24 * 3600
_MAX_NAMES = 1000

_lock = threading.Lock()
# nome -> (errori di fila, quando è scaduto o scade l'attesa, ultimo tentativo)
_failures: "OrderedDict[str, Tuple[int, float, float]]" = OrderedDict()


def attempt(key: str) -> int:
    """Prima di controllare una password: i secondi da aspettare, o 0. Il tentativo si conta già qui come sbagliato, così
    molte richieste insieme non passano prima che la prima finisca; `succeeded` lo toglie."""
    now = time.monotonic()
    with _lock:
        count, until, last = _failures.get(key, (0, 0.0, now))
        if now < until:
            return int(until - now) + 1
        if now - last > _FORGET_S:
            count = 0
        count += 1
        wait = min(FIRST_WAIT_S * 2 ** min(count - FREE, 10), MAX_WAIT_S) if count >= FREE else 0
        _failures[key] = (count, now + wait, now)
        _failures.move_to_end(key)
        if len(_failures) > _MAX_NAMES:
            # Prima chi non sta aspettando: molti nomi inventati non devono togliere l'attesa a quello vero
            del _failures[next((k for k, (_, wait_until, _) in _failures.items() if wait_until <= now), next(iter(_failures)))]
        return 0


def succeeded(key: str) -> None:
    with _lock:
        _failures.pop(key, None)


def reset() -> None:
    with _lock:
        _failures.clear()
