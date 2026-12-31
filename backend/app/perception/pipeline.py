"""I passi in fila: ricezione (limiti e regole), filtro, episodi, estrazione, conservazione, e il lavoratore che li muove.

Un lavoratore solo: prima le caselle di posta da leggere (app.perception.mail, ogni tanti minuti), poi le osservazioni in
attesa del filtro, poi un episodio alla volta, poi la ricerca dei progetti
tra gli appunti (app.notes.suggest), che gira anche a percezione spenta. Le chiamate al modello hanno la precedenza più
bassa (app.tasks.gate); l'estrazione e la ricerca aspettano anche che non ci siano turni in corso."""
import logging
import sqlite3
import threading
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from typing import Any, Deque, Dict, List, Optional, Sequence

from app.agent import background_gate
from app.llm.providers import LLMUnavailableError
from app.notes import suggest
from app.perception import config, episodes, extraction, gate, limits, mail, proposals, rules, sources, store
from app.perception.contract import LOCAL_ZONE, Observation
from app.review import service as review
from app.review import store as review_store
from app.security.flows import FlowDenied

logger = logging.getLogger("perception")

POLL_SECONDS = 2.0
PURGE_SECONDS = 600.0
# L'estrazione aspetta i turni in corso, ma un turno rimasto aperto per errore non la ferma per sempre
MAX_WAIT_SECONDS = 180.0
# Fallimenti che non sono di ciò che si sta lavorando (il modello non si può chiamare, la rete, il disco o l'archivio non
# rispondono): si riprova, e non si perde nulla. Con ogni altro errore la riga o l'episodio si mettono da parte: gli altri
# non aspettano lui
_OUTAGES = (LLMUnavailableError, FlowDenied, OSError, sqlite3.OperationalError)

_stop = threading.Event()
_wake = threading.Event()
_thread: Optional[threading.Thread] = None
_step_lock = threading.Lock()
_blocked_since: Optional[float] = None
# Il contesto del filtro, solo in memoria: le ultime osservazioni di ogni origine, anche quelle scartate
_recent: Dict[str, Deque[Observation]] = {}


class Disabled(RuntimeError):
    """La percezione è spenta: non si accetta nulla."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --- Ricezione ---------------------------------------------------------------------------------------

def _receive(conn: sqlite3.Connection, observation: Observation, now: datetime) -> str:
    """Le regole su un'osservazione: `queued`, `discarded` o `duplicates` (id già ricevuto). Chi chiama tiene `store.LOCK`."""
    received, at = store.stamp(now), store.stamp(observation.at)
    if store.received(conn, observation):
        store.count(conn, "repeated")
        return "duplicates"
    policy = sources.touch(conn, observation.source_id, received)
    digest = rules.digest(observation)
    duplicate = conn.execute(
        "SELECT 1 FROM seen WHERE source_id = ? AND digest = ? AND at BETWEEN ? AND ?",
        (observation.source_id, digest, store.stamp(observation.at - rules.DUPLICATE_WINDOW),
         store.stamp(observation.at + rules.DUPLICATE_WINDOW))).fetchone() is not None
    recent = conn.execute(
        "SELECT COUNT(*) FROM seen WHERE source_id = ? AND kept = 1 AND at > ? AND at <= ?",
        (observation.source_id, store.stamp(observation.at - rules.RATE_WINDOW), at)).fetchone()[0]
    measure, previous = rules.measure_of(observation), None
    if measure is not None:
        row = conn.execute("SELECT value, passed_value, zone FROM readings WHERE source_id = ? AND name = ?",
                           (observation.source_id, measure)).fetchone()
        previous = rules.Reading(*row) if row else None
    decision = rules.check(observation, policy, duplicate=duplicate, recent=recent, previous=previous)
    if decision.reason == "not_requested":
        digest = ""  # non ascoltata: la stessa frase chiesta subito dopo non è un doppione
        store.count(conn, "mode_discarded")
    conn.execute("INSERT INTO seen (id, source_id, at, received_at, digest, kept) VALUES (?, ?, ?, ?, ?, ?)",
                 (observation.id, observation.source_id, at, received, digest, int(decision.keep)))
    if decision.reading:
        conn.execute("INSERT OR REPLACE INTO readings (source_id, name, value, passed_value, zone)"
                     " VALUES (?, ?, ?, ?, ?)", (observation.source_id, decision.measure, decision.reading.value,
                                                 decision.reading.passed_value, decision.reading.zone))
    store.count(conn, "received")
    if not decision.keep:
        store.count(conn, "rules_discarded")
        return "discarded"
    store.add_observation(conn, observation, received)
    return "queued"


def ingest(observations: Sequence[Observation], now: Optional[datetime] = None, *,
           device_id: Optional[str] = None) -> Dict[str, int]:
    """Riceve un gruppo di osservazioni, in ordine di tempo. Idempotente su fonte e id. Quelle con un'ora fuori dalla finestra
    si contano e non entrano; le altre sì, tutte insieme o nessuna (limits.Refused). `device_id`: il dispositivo che le
    manda, None per la chiave dell'API."""
    if not config.enabled():
        raise Disabled()
    now = now or _now()
    timely = [limits.in_utc(o) for o in observations if limits.timely(o, now)]
    result = {"received": len(observations), "queued": 0, "discarded": 0, "duplicates": 0,
              "out_of_time": len(observations) - len(timely)}
    with store.LOCK:  # i limiti e le scritture insieme
        with store.connect() as conn:
            new = {(o.source_id, o.id): o for o in timely if not store.received(conn, o)}
            limits.admit(conn, device_id, list(new.values()))
        for observation in sorted(timely, key=lambda o: o.at):
            with store.connect() as conn:
                outcome = _receive(conn, observation, now)
            result[outcome] += 1
        with store.connect() as conn:
            store.count(conn, "out_of_time", result["out_of_time"])
    _wake.set()
    return result


def check_mail(integration_ids: Sequence[str], now: Optional[datetime] = None) -> None:
    """Un giro sulle caselle. I messaggi non passano dai limiti di ritmo di chi manda osservazioni (arrivano a blocchi);
    la coda del filtro ha comunque il suo tetto, e la fonte spenta vale."""
    mail.run(integration_ids, now or _now(), _receive, aborted=_stop.is_set)
    _wake.set()


# --- Filtro ------------------------------------------------------------------------------------------

def _previous(observation: Observation) -> List[Observation]:
    """Le ultime osservazioni della stessa origine, se abbastanza vicine nel tempo."""
    return [o for o in _recent.get(observation.source_id, ())
            if timedelta(0) <= observation.at - o.at <= episodes.SILENCE]


def _gate_one(observation: Observation, now: datetime) -> None:
    if observation.kind in ("event", "reading"):  # bastano le regole
        result = gate.Result(True)
    else:
        result = gate.classify(observation, _previous(observation), aborted=_stop.is_set)
    if result.failed and _stop.is_set():
        return  # la chiamata è stata interrotta dallo spegnimento: resta in attesa
    if result.passed:
        episodes.add(observation, result.categories, result.failed, now)
    else:
        store.delete_observation(observation.source_id, observation.id)
    # Il contesto del filtro solo ora: una che non si riesce a lavorare non deve entrare nel prompt di quelle dopo
    if observation.kind != "message":  # un messaggio non è il contesto di un altro
        _recent.setdefault(observation.source_id, deque(maxlen=gate.CONTEXT_SIZE)).append(observation)
    if not result.passed:
        with store.connect() as conn:
            store.count(conn, "gate_discarded")
        return
    with store.connect() as conn:
        store.count(conn, "passed")
        store.count(conn, "gate_failed", int(result.failed))
    if result.failed:
        store.set_error("gate", result.error)


# --- Estrazione --------------------------------------------------------------------------------------

def _extract_one(episode: Dict[str, Any], now: datetime) -> None:
    try:
        observations = store.episode_observations(episode["id"])
        if observations:
            candidates, dropped = extraction.extract(observations, proposals.pending(), aborted=_stop.is_set)
        else:  # già cancellate dalla conservazione
            candidates, dropped = [], 0
        values = config.values()
        with store.LOCK, store.connect() as conn:
            created = proposals.record(conn, candidates, episode["source_id"], now,
                                       alerts_per_day=values["alerts_per_day"], quiet_hours=values["quiet_hours"])
            mail.count_proposals(conn, episode["source_id"], created)
            episodes.finish(conn, episode["id"])
            store.count(conn, "extracted", int(bool(observations)))
            store.count(conn, "proposals_unsupported", dropped)
    except Exception as e:
        if _stop.is_set():
            return
        invalid = isinstance(e, extraction.InvalidAnswer)
        retry = invalid or isinstance(e, _OUTAGES)
        logger.warning(f"Estrazione dell'episodio {episode['id']} non riuscita ({type(e).__name__}): "
                       f"{'si riprova' if retry else 'messo da parte'}")
        if retry:
            episodes.postpone(episode["id"], now, invalid=invalid)
        else:
            episodes.set_aside(episode["id"])
        store.set_error("extract", type(e).__name__)


def _conversations_first() -> bool:
    """True finché l'estrazione e la ricerca tra gli appunti devono aspettare i turni in corso."""
    global _blocked_since
    if not background_gate.active_turns():
        _blocked_since = None
        return False
    _blocked_since = _blocked_since or time.monotonic()
    if time.monotonic() - _blocked_since < MAX_WAIT_SECONDS:
        return True
    _blocked_since = None  # stavolta passa; la prossima aspetta di nuovo
    return False


def process_next(now: Optional[datetime] = None) -> bool:
    """Un passo di lavoro: quello della percezione, la ricerca tra gli appunti o una conversazione della revisione (app.review). False se non c'era niente da fare."""
    now = now or _now()
    with _step_lock:
        if config.enabled():
            mailboxes = mail.due(now)
            if mailboxes:
                check_mail(mailboxes, now)
                return True
            if _perceive(now):
                return True
        else:
            _recent.clear()
        if suggest.due(now) and not _conversations_first():
            suggest.run(now, aborted=_stop.is_set)
            return True
        if review.due(now) and not _conversations_first():
            review.step(now, aborted=_stop.is_set)
            return True
    return False


def _perceive(now: datetime) -> bool:
    """Chiude gli episodi scaduti, poi filtra un'osservazione o estrae un episodio. False se non c'era niente da fare."""
    episodes.close_due(now)
    pending = store.next_pending()
    if pending:
        try:
            _gate_one(store.observation_of(pending), now)
        except _OUTAGES:
            raise
        except Exception as e:
            if not _stop.is_set():
                logger.warning(f"Filtro: un'osservazione non si riesce a lavorare ({type(e).__name__}): messa da parte")
                store.set_aside(pending["source_id"], pending["id"])
                store.set_error("gate", type(e).__name__)
        return True
    episode = episodes.next_to_extract(now)
    if episode and not _conversations_first():
        _extract_one(episode, now)
        return True
    return False


# --- Conservazione -----------------------------------------------------------------------------------

def purge(now: Optional[datetime] = None) -> None:
    """Cancella ciò che ha passato i giorni di conservazione: restano le proposte accettate, quelle in attesa senza le
    parole citate (app.perception.proposals) e i conteggi. Gira anche a percezione spenta."""
    now = now or _now()
    days = config.values()["retention_days"]
    cutoff = store.stamp(now - timedelta(days=days))
    with store.LOCK, store.connect() as conn:
        expired = conn.execute("DELETE FROM observations WHERE received_at < ?", (cutoff,)).rowcount
        expired += proposals.purge(conn, now, days)
        conn.execute("DELETE FROM seen WHERE received_at < ?", (cutoff,))
        conn.execute("DELETE FROM episodes WHERE last_added_at < ?", (cutoff,))
        store.count(conn, "expired", expired)
    review_store.purge(now)


# --- Lavoratore --------------------------------------------------------------------------------------

def _run() -> None:
    next_purge = 0.0
    while not _stop.is_set():
        worked = False
        try:
            if time.monotonic() >= next_purge:
                next_purge = time.monotonic() + PURGE_SECONDS
                purge()
            worked = process_next()
        except Exception as e:
            logger.error(f"Percezione: passo non riuscito ({type(e).__name__})")
        if not worked:
            _wake.wait(POLL_SECONDS)
            _wake.clear()


def recover() -> None:
    """All'avvio: gli episodi rimasti aperti si chiudono, le accettazioni interrotte tornano in attesa."""
    episodes.close_all("restart")
    proposals.recover()


def start() -> None:
    global _thread
    recover()
    if _thread is not None and _thread.is_alive():
        return
    _stop.clear()
    _thread = threading.Thread(target=_run, name="perception", daemon=True)
    _thread.start()


def stop() -> None:
    """Ferma il lavoratore e chiude gli episodi aperti: si estraggono al prossimo avvio."""
    global _thread
    _stop.set()
    _wake.set()
    if _thread is not None:
        _thread.join(timeout=5)
        _thread = None
    episodes.close_all("shutdown")
    _recent.clear()


def settings_changed() -> None:
    if not config.enabled():
        _recent.clear()
    wake()


def wake() -> None:
    """C'è qualcosa da fare: il lavoratore non aspetta il prossimo giro."""
    _wake.set()


def status() -> Dict[str, Any]:
    today = datetime.now(LOCAL_ZONE).date().isoformat()
    return {**config.values(), "counts": store.counts(), "today": store.counts(today), "waiting": store.waiting(),
            "last_error": store.last_error()}
