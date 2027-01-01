"""Lavoro in background che aspetta i turni in streaming.

Un contatore dei turni attivi e un solo thread daemon, avviato al primo lavoro, eseguono i lavori uno alla volta in
ordine FIFO. Un lavoro parte quando `active_turns()` è 0; l'attesa massima (`max_wait`, default 180 s: anche un turno rimasto aperto per errore non ferma la memoria a lungo) scatta da quando
il lavoro è il prossimo in coda. Scaduta, parte comunque. Con la GPU occupata da un gioco aspetta la fine della partita, senza
quel limite (app.llm.gpu_reservation). Un'eccezione si registra e il thread continua.

Il contesto (`contextvars`) è quello di chi accoda, copiato in quel momento: il thread del gate non lo eredita.
"""
import contextvars
import logging
import threading
import time
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Callable, Deque, Iterator, Optional

logger = logging.getLogger("background_gate")

# Ogni quanto il lavoratore ricontrolla l'attesa massima. La fine di un turno lo sveglia subito, via condition.
_poll_interval = 0.05
_max_wait = 180.0

_condition = threading.Condition()
_active = 0
_queue: Deque["_Job"] = deque()
_worker: Optional[threading.Thread] = None


@dataclass
class _Job:
    fn: Callable[..., Any]
    args: tuple
    kwargs: dict
    name: str
    context: contextvars.Context
    max_wait: float


def set_poll_interval(seconds: float) -> None:
    """Intervallo con cui il lavoratore ricontrolla `max_wait`. Vale dal prossimo controllo."""
    global _poll_interval
    _poll_interval = seconds


def set_max_wait(seconds: float) -> None:
    """Attesa massima di default, per i lavori che non ne passano una. Vale per i lavori accodati dopo."""
    global _max_wait
    _max_wait = seconds


def active_turns() -> int:
    with _condition:
        return _active


def turn_started() -> None:
    """Un turno ha cominciato a streamare."""
    global _active
    with _condition:
        _active += 1


def turn_finished() -> None:
    """Un turno ha finito di streamare. Non scende sotto zero."""
    global _active
    with _condition:
        if _active > 0:
            _active -= 1
        _condition.notify_all()


@contextmanager
def active_turn() -> Iterator[None]:
    """Conta un turno attivo per la durata del blocco, anche se il blocco fallisce."""
    turn_started()
    try:
        yield
    finally:
        turn_finished()


def run_when_idle(fn: Callable[..., Any], *args: Any, name: str = "job", max_wait: Optional[float] = None,
                  **kwargs: Any) -> None:
    """Accoda `fn` sul lavoratore unico. `max_wait` None usa il default del modulo."""
    job = _Job(fn, args, kwargs, name, contextvars.copy_context(), _max_wait if max_wait is None else max_wait)
    with _condition:
        _queue.append(job)
        _ensure_worker()
        _condition.notify_all()


def _ensure_worker() -> None:
    """Chiamata con `_condition` già preso. Il thread è daemon: non tiene in piedi il processo."""
    global _worker
    if _worker is not None and _worker.is_alive():
        return
    _worker = threading.Thread(target=_worker_loop, name="background-gate", daemon=True)
    _worker.start()


def _after_the_game(name: str) -> None:
    from app.llm import gpu_reservation  # import locale: il gate si carica prima dei provider
    gpu_reservation.wait_until_free(None, f"Lavoro in background '{name}'")


def _worker_loop() -> None:
    while True:
        with _condition:
            while not _queue:
                _condition.wait()
            job = _queue[0]
            deadline = time.monotonic() + job.max_wait
            while _active > 0 and time.monotonic() < deadline:
                remaining = deadline - time.monotonic()
                _condition.wait(timeout=min(_poll_interval, max(0.0, remaining)))
            overdue = _active > 0
            _queue.popleft()
        if overdue:
            logger.info(f"Lavoro in background '{job.name}' avviato con un turno ancora attivo: "
                        f"attesa di {job.max_wait:g}s scaduta")
        try:
            job.context.run(_after_the_game, job.name)
            job.context.run(job.fn, *job.args, **job.kwargs)
        except Exception:
            logger.exception(f"Lavoro in background '{job.name}' non riuscito")
