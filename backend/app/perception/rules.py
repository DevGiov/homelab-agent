"""Le regole, senza modello: fonte spenta, testo vuoto, doppioni, orari di silenzio, modalità di ascolto, limite per
minuto, soglie delle misure. Funzioni pure: chi le chiama dice cosa si sa già della fonte, senza dire quale fonte sia.

Di un messaggio (la posta) valgono solo le prime due: si legge a blocchi, quando si può, e ogni messaggio è suo."""
import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Mapping, Optional

from app.perception.contract import LOCAL_ZONE, Observation, normalize

# Lo stesso contenuto entro questo tempo è un doppione (un reinvio, un sensore che scatta due volte)
DUPLICATE_WINDOW = timedelta(seconds=10)
# Osservazioni tenute per fonte in un minuto, contato sull'ora dell'osservazione: un invio in ritardo non è un'alluvione
RATE_PER_MINUTE = 30
RATE_WINDOW = timedelta(seconds=60)


@dataclass(frozen=True)
class Threshold:
    """Soglie di una misura. `min`/`max`: passa quando il valore esce o rientra nell'intervallo. `change`: passa quando
    si scosta almeno di tanto dall'ultimo passato."""
    min: Optional[float] = None
    max: Optional[float] = None
    change: Optional[float] = None


@dataclass(frozen=True)
class SourcePolicy:
    enabled: bool = True
    mode: str = "on_request"  # on_request | scheduled | continuous
    quiet_hours: str = ""
    scheduled_hours: str = ""  # quando ascolta una fonte `scheduled`
    thresholds: Mapping[str, Threshold] = field(default_factory=dict)


@dataclass(frozen=True)
class Reading:
    """Lo stato di una misura dopo l'ultima lettura."""
    value: float
    passed_value: Optional[float]
    zone: str  # below | in | above


@dataclass(frozen=True)
class Decision:
    keep: bool
    reason: str = ""  # disabled | empty | duplicate | quiet | not_requested | rate | threshold
    measure: str = ""
    reading: Optional[Reading] = None


def digest(observation: Observation) -> str:
    content = [observation.kind, normalize(observation.text), observation.data, observation.media]
    return hashlib.sha256(json.dumps(content, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def within(hours: str, clock: str) -> bool:
    """Se l'ora `HH:MM` è dentro `HH:MM-HH:MM` (anche a cavallo della mezzanotte). Vuoto: mai."""
    if not hours:
        return False
    start, end = hours.split("-")
    return start <= clock < end if start <= end else clock >= start or clock < end


def in_hours(hours: str, at: datetime) -> bool:
    """`within` con l'ora di Roma di `at`."""
    return within(hours, at.astimezone(LOCAL_ZONE).strftime("%H:%M"))


def _listens(observation: Observation, policy: SourcePolicy) -> bool:
    """La modalità vale per il parlato: senza il tasto o la parola di attivazione passa solo da una fonte `continuous`, o
    `scheduled` nelle sue ore."""
    if observation.kind != "speech" or observation.requested or policy.mode == "continuous":
        return True
    return policy.mode == "scheduled" and in_hours(policy.scheduled_hours, observation.at)


def measure_of(observation: Observation) -> Optional[str]:
    """Il nome della misura di una lettura numerica (`data.value`, con `data.name`), o None se non lo è."""
    value = observation.data.get("value")
    if observation.kind != "reading" or isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return str(observation.data.get("name") or "value")


def _reading(value: float, threshold: Optional[Threshold], previous: Optional[Reading]) -> tuple:
    """(passa, stato nuovo). Senza soglie passa un valore diverso dal precedente."""
    zone = "in"
    if threshold and threshold.min is not None and value < threshold.min:
        zone = "below"
    if threshold and threshold.max is not None and value > threshold.max:
        zone = "above"
    passed_value = previous.passed_value if previous else None
    if threshold is None or (threshold.min is None and threshold.max is None and threshold.change is None):
        passes = previous is None or value != previous.value
    else:
        passes = zone != (previous.zone if previous else "in")
        if threshold.change is not None:
            passes = passes or passed_value is None or abs(value - passed_value) >= threshold.change
    return passes, Reading(value, value if passes else passed_value, zone)


def check(observation: Observation, policy: SourcePolicy, *, duplicate: bool = False, recent: int = 0,
          previous: Optional[Reading] = None) -> Decision:
    """`duplicate`: lo stesso contenuto c'è già nella finestra. `recent`: osservazioni tenute nell'ultimo minuto.
    `previous`: lo stato della stessa misura."""
    if not policy.enabled:
        return Decision(False, "disabled")
    if not observation.text.strip() and not observation.data:
        return Decision(False, "empty")
    if observation.kind == "message":
        # Cinquanta insieme dopo una notte, anche con lo stesso testo o arrivati nel silenzio: niente ritmo, doppioni né
        # orari, che scartandoli li perderebbero
        return Decision(True)
    if duplicate:
        return Decision(False, "duplicate")
    if in_hours(policy.quiet_hours, observation.at):
        return Decision(False, "quiet")
    if not _listens(observation, policy):
        return Decision(False, "not_requested")
    if recent >= RATE_PER_MINUTE:
        return Decision(False, "rate")
    measure = measure_of(observation)
    if measure is None:
        return Decision(True)
    passes, state = _reading(float(observation.data["value"]), policy.thresholds.get(measure), previous)
    return Decision(passes, "" if passes else "threshold", measure, state)
