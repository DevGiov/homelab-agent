"""Metriche per turno (chat o run di automazione) e per singola chiamata LLM.

`observe_turn` apre il turno in un contextvar: le chiamate LLM fatte nello stesso contesto vi si
sommano, le chiamate ai tool si contano a fine turno dall'audit log (che le registra tutte, anche
quelle eseguite in parallelo su altri thread). Registrare una metrica non fa mai fallire il turno.
"""
import contextvars
import logging
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Callable, Iterator, Optional

from app.llm import costs
from app.observability import store
from app.security import audit_log

logger = logging.getLogger("observability")


@dataclass
class TurnTrace:
    key: str  # thread della chat o run dell'automazione
    source: str  # "chat" | "automation"
    started_at: str = field(default_factory=store.now_iso)
    started: float = field(default_factory=time.monotonic)
    mode: Optional[str] = None
    model: Optional[str] = None
    status: str = "ok"  # ok | error | stopped
    error: Optional[str] = None
    llm_calls: int = 0
    llm_ms: int = 0
    prompt_tokens: int = 0
    cached_tokens: int = 0
    completion_tokens: int = 0
    # L'istante (time.monotonic) del primo pezzo della risposta mandato a chi ha chiesto; None se non si trasmette
    answered_at: Optional[Callable[[], Optional[float]]] = None


_current_turn: contextvars.ContextVar[Optional[TurnTrace]] = contextvars.ContextVar("current_turn", default=None)


@contextmanager
def observe_turn(key: str, source: str, stopped: Optional[Callable[[], bool]] = None,
                 answered_at: Optional[Callable[[], Optional[float]]] = None) -> Iterator[TurnTrace]:
    """Misura il blocco come un turno; un'eccezione lo registra come errore e prosegue. `stopped` segnala l'interruzione,
    `answered_at` dice quando è partito il primo pezzo della risposta (letto a fine turno)."""
    trace = TurnTrace(key=key, source=source, answered_at=answered_at)
    token = _current_turn.set(trace)
    try:
        yield trace
    except Exception as e:
        trace.status, trace.error = "error", str(e)[:500]
        raise
    finally:
        _current_turn.reset(token)
        if trace.status == "ok" and stopped and stopped():
            trace.status = "stopped"
        _save_turn(trace)


@contextmanager
def capture_llm_calls(key: str) -> Iterator[TurnTrace]:
    """Somma le chiamate LLM del blocco come un turno, senza registrarlo tra i turni (per le valutazioni dei modelli)."""
    trace = TurnTrace(key=key, source="eval")
    token = _current_turn.set(trace)
    try:
        yield trace
    finally:
        _current_turn.reset(token)


def _stored_error(error: Optional[str]) -> Optional[str]:
    """Il testo di un errore può ripetere il messaggio: di un turno in incognito si salva solo che c'è stato."""
    from app.memory import chat_modes

    return "Errore in un turno in incognito" if error and chat_modes.incognito_turn() else error


def _save_turn(trace: TurnTrace) -> None:
    try:
        tool_calls, tool_errors = audit_log.count_calls(trace.key, trace.started_at)
        answered = trace.answered_at() if trace.answered_at else None
        store.insert_turn(
            {
                "ts": trace.started_at,
                "turn_key": trace.key,
                "source": trace.source,
                "mode": trace.mode,
                "model": trace.model,
                "status": trace.status,
                "duration_ms": int((time.monotonic() - trace.started) * 1000),
                "llm_ms": trace.llm_ms,
                "llm_calls": trace.llm_calls,
                "prompt_tokens": trace.prompt_tokens,
                "cached_tokens": trace.cached_tokens,
                "completion_tokens": trace.completion_tokens,
                "tool_calls": tool_calls,
                "tool_errors": tool_errors,
                "error": _stored_error(trace.error),
                "first_answer_ms": None if answered is None else int((answered - trace.started) * 1000),
            }
        )
    except Exception as e:
        logger.warning(f"Metriche del turno '{trace.key}' non salvate: {e}")


def record_llm_call(
    *,
    provider: str,
    model: Optional[str],
    duration_ms: int,
    prompt_tokens: int = 0,
    cached_tokens: int = 0,
    completion_tokens: int = 0,
    prompt_ms: Optional[int] = None,
    completion_ms: Optional[int] = None,
    error: Optional[str] = None,
    label: Optional[str] = None,
    destination: Optional[str] = None,
    role: Optional[str] = None,
    fallback: Optional[str] = None,
    effort: Optional[str] = None,
    effort_sent: Optional[str] = None,
    reasoning_tokens: Optional[int] = None,
    first_token_ms: Optional[int] = None,
    load_ms: Optional[int] = None,
    concurrent: Optional[int] = None,
    error_type: Optional[str] = None,
) -> None:
    """Registra una chiamata LLM e la somma al turno in corso, se c'è (le chiamate in background non ne hanno)."""
    trace = _current_turn.get()
    if trace is not None:
        trace.llm_calls += 1
        trace.llm_ms += duration_ms
        trace.prompt_tokens += prompt_tokens
        trace.cached_tokens += cached_tokens
        trace.completion_tokens += completion_tokens
        trace.model = model or trace.model
        if error and trace.error is None:
            trace.error = f"LLM: {error}"
    try:
        # Col prezzo di adesso, salvato con la chiamata; senza prezzo (o se non si legge) costa zero
        try:
            cost = costs.call_cost(provider, model, prompt_tokens, cached_tokens, completion_tokens)
        except Exception as e:
            logger.warning(f"Costo della chiamata LLM non calcolato: {e}")
            cost = 0.0
        store.insert_llm_call(
            {
                "turn_key": trace.key if trace else None,
                "provider": provider,
                "model": model,
                "prompt_tokens": prompt_tokens,
                "cached_tokens": cached_tokens,
                "completion_tokens": completion_tokens,
                "prompt_ms": prompt_ms,
                "completion_ms": completion_ms,
                "duration_ms": duration_ms,
                "error": _stored_error(error),
                "label": label,
                "destination": destination,
                "role": role,
                "cost_usd": cost,
                "fallback": fallback,
                "effort": effort,
                "effort_sent": effort_sent,
                "reasoning_tokens": reasoning_tokens,
                "first_token_ms": first_token_ms,
                "load_ms": load_ms,
                "concurrent": concurrent,
                "error_type": error_type,
            }
        )
    except Exception as e:
        logger.warning(f"Metriche della chiamata LLM non salvate: {e}")
