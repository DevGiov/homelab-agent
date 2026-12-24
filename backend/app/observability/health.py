"""Campionamento periodico della salute dei servizi esterni e pulizia delle metriche scadute.

Servizi: llama.cpp, SearXNG e ogni server MCP attivo. llama.cpp ha un endpoint di stato e deve
rispondere 200; per gli altri basta una risposta sotto il 500 (un endpoint MCP
interrogato in GET risponde 405/406 ma è raggiungibile).
"""
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Dict, List, Optional

import httpx

from app.core import runtime_settings
from app.core.config import settings
from app.mcp.hub import get_mcp_hub
from app.observability import store, system_config
from app.registry import search_config

logger = logging.getLogger("health_sampler")

PROBE_TIMEOUT_SECONDS = 5.0
STATUS_TIMEOUT_SECONDS = 2.0  # lo stato nelle impostazioni: la scheda aspetta la risposta
PURGE_EVERY_SECONDS = 24 * 3600


@dataclass
class Target:
    service: str
    url: str
    headers: Optional[Dict[str, str]] = None
    require_200: bool = False


def targets() -> List[Target]:
    searxng_url = search_config.searxng_config().url
    return [
        Target("llamacpp", f"{settings.llama_cpp_url.rstrip('/')}/models", require_200=True),
        # SearXNG è opzionale: senza URL non c'è niente da controllare
        *([Target("searxng", searxng_url)] if searxng_url else []),
        *(Target(f"mcp:{s.id}", s.url) for s in get_mcp_hub().servers() if s.enabled),
    ]


def probe(target: Target, timeout: float = PROBE_TIMEOUT_SECONDS) -> Dict[str, object]:
    start = time.monotonic()
    try:
        with httpx.Client(timeout=timeout, follow_redirects=True) as client:
            res = client.get(target.url, headers=target.headers)
        ok = res.status_code == 200 if target.require_200 else res.status_code < 500
        error = None if ok else f"HTTP {res.status_code}"
    except Exception as e:
        ok, error = False, str(e)[:200] or type(e).__name__
    return {"service": target.service, "ok": ok, "latency_ms": int((time.monotonic() - start) * 1000), "error": error}


def sample_once() -> List[Dict[str, object]]:
    probes = targets()
    with ThreadPoolExecutor(max_workers=len(probes)) as pool:
        samples = list(pool.map(probe, probes))
    store.insert_health_samples(samples)
    return samples


class HealthSampler:
    """Thread daemon: un campione ogni `interval_s` secondi, pulizia una volta al giorno (anche subito dopo l'avvio)."""

    def __init__(self, interval_s: int):
        self.interval_s = interval_s
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._last_purge = 0.0

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="health-sampler", daemon=True)
        self._thread.start()
        logger.info(f"Campionamento salute dei servizi ogni {self.interval_s} s")

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                sample_once()
                if time.time() - self._last_purge > PURGE_EVERY_SECONDS:
                    # `get` e non `system_settings`: se la lettura fallisce non si cancella con il predefinito
                    days = runtime_settings.get(system_config.SECTION_ID, "metrics_retention_days")
                    removed = store.purge_older_than(days)
                    self._last_purge = time.time()
                    if removed:
                        logger.info(f"Metriche più vecchie di {days} giorni rimosse: {removed} righe")
            except Exception as e:
                logger.warning(f"Campionamento salute non riuscito: {e}")
            self._stop.wait(self.interval_s)


_sampler: Optional[HealthSampler] = None


def start_sampler() -> None:
    global _sampler
    interval = system_config.system_settings().metrics_sample_interval_s
    if interval > 0 and _sampler is None:
        _sampler = HealthSampler(interval)
        _sampler.start()


def sampler_running() -> bool:
    return _sampler is not None and _sampler._thread is not None and _sampler._thread.is_alive()


def stop_sampler() -> None:
    global _sampler
    if _sampler is not None:
        _sampler.stop()
        _sampler = None
