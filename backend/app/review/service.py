"""Quando la revisione gira (docs/review/REVIEW_DESIGN.md): spenta di base, di notte una volta alla settimana se accesa, o
subito se l'utente lo chiede. La fa il lavoratore della percezione, una conversazione per passo: un riavvio non perde niente."""
import json
import logging
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Mapping, Optional

from app.agent.llm_calls import LLMCallFailed
from app.llm.providers import LLMUnavailableError
from app.perception.contract import LOCAL_ZONE
from app.review import find, group, store
from app.security.flows import FlowDenied, Label

logger = logging.getLogger("review")

EVERY = timedelta(days=7)
NIGHT = (2, 6)  # ora di Roma
WINDOW = timedelta(days=14)
CONTEXT = 4  # messaggi già letti che si rileggono per capire quelli nuovi
MAX_CONVERSATIONS = 60  # per giro: le altre la volta dopo
MIN_ERRORS, ERROR_SHARE = 3, 0.2
OUTAGE_RETRY = timedelta(minutes=5)
MAX_FAILURES = 3
# Il modello non c'è: si aspetta. Ogni altro errore può dipendere da quella conversazione, che si mette da parte
_OUTAGES = (LLMUnavailableError, FlowDenied, OSError, sqlite3.OperationalError)
_OUTAGE_KINDS = ("model_unavailable", "overloaded")
AFTER_FAILURE = timedelta(days=1)
REDACTED = "[messaggio riservato]"


def _time(key: str) -> Optional[datetime]:
    value = store.state(key)
    return datetime.fromisoformat(value) if value else None


def enabled() -> bool:
    return store.state("enabled") == "1"


def running() -> bool:
    return store.state("started_at") is not None


def status() -> Dict[str, Any]:
    return {"enabled": enabled(), "running": running(), "last_run": store.state("last_run"),
            "conversations": int(store.state("conversations") or 0), "problems": store.count_loose(),
            "failed": store.state("failed") == "1"}


def set_enabled(on: bool) -> None:
    """Spegnerla ferma anche un giro in corso: ciò che ha letto resta letto, le proposte si faranno la volta dopo."""
    store.set_state(enabled=int(on), **({} if on else {"started_at": None}))


def request(now: Optional[datetime] = None) -> Optional[str]:
    """L'utente vuole la revisione adesso: None se si farà, altrimenti `running`."""
    if running():
        return "running"
    _start(now or datetime.now(timezone.utc))
    return None


def _start(now: datetime) -> None:
    if store.state("since") is None:  # da qui in poi niente si perde, anche dopo una lunga pausa
        store.set_state(since=(now - WINDOW).isoformat())
    store.set_state(started_at=now.isoformat(), done=0, failures=0, retry_at=None, aside="[]")


def due(now: datetime) -> bool:
    if running():
        retry = _time("retry_at")
        return retry is None or now >= retry
    if not enabled() or not NIGHT[0] <= now.astimezone(LOCAL_ZONE).hour < NIGHT[1]:
        return False
    last, tried = _time("last_run"), _time("tried_at")
    return (last is None or now - last >= EVERY) and (tried is None or now - tried >= AFTER_FAILURE)


def _messages(thread_id: str) -> List[Dict[str, Any]]:
    from app.memory import thread_store

    found = []
    for message in thread_store.get_thread_messages(thread_id):
        secret = Label.parse(message["sensitivity"]["label"]) >= Label.SECRET
        # La versione che l'utente vede: una risposta rifatta ne ha più d'una
        versions, index = message["versions"] or [], message["versionIndex"]
        content = (versions[index].get("content") if 0 <= index < len(versions) else None) or message["content"]
        found.append({"id": message["id"], "sender": message["sender"], "content": REDACTED if secret else content,
                      "is_error": message["isError"], "steps": [] if secret else message["execution_trace"] or []})
    return found


def _tools(messages: List[Mapping[str, Any]]) -> Dict[str, List[str]]:
    """Gli strumenti che si vedono intorno a ogni messaggio: i suoi e, per una richiesta o una correzione, quelli delle risposte
    accanto."""
    own = [sorted({s["tool_name"] for s in m["steps"] if s.get("tool_name")}) for m in messages]
    return {m["id"]: sorted({name for near in own[max(0, i - 1):i + 2] for name in near}) for i, m in enumerate(messages)}


def _read(thread_id: str, mark: str, now: datetime, aborted: Callable[[], bool]) -> None:
    messages = _messages(thread_id)
    if not messages:
        raise ValueError("messaggi non leggibili")
    start = store.read_until(thread_id)
    start = 0 if start >= len(messages) else max(0, start - CONTEXT)
    found = find.find(messages[start:], aborted=aborted)
    # Una risposta non valida non ferma il giro: la conversazione conta come letta
    store.save_read(thread_id, mark, found or [], _tools(messages), now,
                    lambda: {m["id"]: find.shown_text(m) for m in _messages(thread_id)})


def _propose(now: datetime, aborted: Callable[[], bool]) -> int:
    failing = store.failing_tools(now - WINDOW, MIN_ERRORS, ERROR_SHARE)
    found = group.group(store.loose_problems(group.MAX_PROBLEMS), failing, store.already_proposed(now), aborted=aborted)
    saved = [store.save_proposal(p.kind, p.title, p.details, p.reason, p.tool, p.problem_ids, bool(p.failing), p.counted_threads, now)
             for p in found or []]
    return sum(1 for s in saved if s)


def _outage(error: Exception) -> bool:
    if isinstance(error, LLMCallFailed):
        return error.kind in _OUTAGE_KINDS
    return isinstance(error, _OUTAGES)


def _stop_failed(now: datetime, unread: List[str]) -> None:
    """Il giro finisce qui: si riprova un'altra notte, da dove si è arrivati."""
    store.unread(unread)
    store.set_state(started_at=None, tried_at=now.isoformat(), failed=1)


def step(now: datetime, aborted: Callable[[], bool] = lambda: False) -> None:
    """Una conversazione, o l'ultimo passo (le proposte). Non solleva."""
    if not running():
        _start(now)
    started, done, failures = _time("started_at"), int(store.state("done") or 0), int(store.state("failures") or 0)
    aside: List[str] = json.loads(store.state("aside") or "[]")
    reading: Optional[tuple] = None
    try:
        if done + len(aside) < MAX_CONVERSATIONS:
            reading = store.next_thread(_time("since"), started)
        if reading:
            _read(*reading, now, aborted)
            store.set_state(done=done + 1, failures=0, retry_at=None)
            return
        if aside and not done:  # nessuna è andata: non sono loro, è il modello
            _stop_failed(now, aside)
            return
        proposals = _propose(now, aborted)
        store.set_state(started_at=None, last_run=now.isoformat(), conversations=done, failed=0)
        logger.info(f"Revisione finita: {done} conversazioni, {proposals} proposte")
    except Exception as e:
        if aborted():
            return
        failures += 1
        logger.warning(f"Revisione: passo non riuscito ({type(e).__name__}), tentativo {failures}")
        if reading and not _outage(e):
            store.set_aside(*reading)
            aside.append(reading[0])
            if failures >= MAX_FAILURES:
                _stop_failed(now, aside[-failures:])
            else:
                store.set_state(failures=failures, aside=json.dumps(aside))
        elif failures >= MAX_FAILURES:
            _stop_failed(now, [])
        else:
            store.set_state(failures=failures, retry_at=(now + OUTAGE_RETRY).isoformat())
