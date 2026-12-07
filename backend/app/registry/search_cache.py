"""Una piccola cache in memoria delle chiamate ai provider di ricerca.

La stessa chiamata (provider, query, lingua, filtro di tempo, numero di risultati) entro `TTL_SECONDS` non rifà la
richiesta a monte: dentro un turno la stessa query può arrivare due volte (prefetch e tool), e due turni vicini
ripetono spesso la domanda. Le risposte con un fallimento non si tengono (al prossimo giro si riprova), e la cache
ha un tetto di voci: la più vecchia esce per prima.
"""
import threading
import time
from collections import OrderedDict
from typing import Any, Callable, Optional, Tuple

TTL_SECONDS = 600
MAX_ENTRIES = 128

_lock = threading.Lock()
_entries: "OrderedDict[Tuple, Tuple[float, Any]]" = OrderedDict()
_clock: Callable[[], float] = time.monotonic


def clear() -> None:
    with _lock:
        _entries.clear()


def size() -> int:
    with _lock:
        return len(_entries)


def _copy(results: Any) -> Any:
    """Una copia: chi riceve il risultato può modificare le voci senza toccare la cache."""
    from app.registry.search_providers import ProviderResults
    return ProviderResults([dict(r) for r in results], getattr(results, "failures", ()), getattr(results, "engines", ()))


def cached_call(provider: str, query: str, language: Optional[str], time_filter: Optional[str], count: int,
                call: Callable[[], Any]) -> Any:
    """Il risultato di `call()`, dalla cache se la stessa chiamata è stata fatta da meno di `TTL_SECONDS`."""
    key = (provider, " ".join(query.split()).casefold(), language or "", time_filter or "", count)
    now = _clock()
    with _lock:
        hit = _entries.get(key)
        if hit and now - hit[0] < TTL_SECONDS:
            _entries.move_to_end(key)
            return _copy(hit[1])
        _entries.pop(key, None)
    results = call()
    if not getattr(results, "failures", None):
        with _lock:
            _entries[key] = (_clock(), _copy(results))
            while len(_entries) > MAX_ENTRIES:
                _entries.popitem(last=False)
    return results
