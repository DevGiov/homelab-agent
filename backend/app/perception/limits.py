"""Che cosa si accetta di ciò che arriva: l'ora, vicina a quella del server."""
from datetime import datetime, timedelta, timezone

from app.perception.contract import Observation

# `at` e `until` stanno intorno all'ora del server: un dispositivo senza rete consegna dopo, un orologio sbagliato no
MAX_PAST = timedelta(days=7)
MAX_FUTURE = timedelta(minutes=5)
MAX_SPAN = timedelta(hours=24)  # da `at` a `until`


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
