"""Lo storico di una cosa: il periodo chiesto e il riassunto per ora o per giorno (docs/home/HOME_DESIGN.md, 4).

Non sa niente di un servizio: un connettore porta le righe già riassunte, oppure i campioni grezzi e `summarize` li
riassume. Le ore sono quelle locali del server."""
from bisect import bisect_right
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from app.connectors.base import History, ThingError

HOUR, DAY = "hour", "day"
PERIODS = (HOUR, DAY)
# Oltre, il periodo si accorcia dalla parte più vecchia: le righe non ci starebbero comunque
MAX_DAYS = {HOUR: 31, DAY: 400}
HOURLY_UP_TO = timedelta(days=2)
MAX_ROWS = 200


@dataclass(frozen=True)
class Period:
    start: datetime  # con il fuso, allineato all'ora o al giorno
    end: datetime
    per: str
    clipped: bool = False


def _when(value: Any, *, end: bool) -> datetime:
    """Un'ora locale (o con lo scarto) come istante con il fuso. Una data da sola è l'inizio del giorno o, come fine,
    l'inizio del giorno dopo."""
    text = str(value).strip()
    try:
        if len(text) == 10:
            day = date.fromisoformat(text) + timedelta(days=1 if end else 0)
            return datetime.combine(day, time()).astimezone()
        return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone()
    except (ValueError, OverflowError) as e:
        raise ThingError("`from` e `to` vanno scritti come AAAA-MM-GG o AAAA-MM-GGTHH:MM.") from e


def period(frm: Any, to: Any = None, per: Any = None, now: Optional[datetime] = None) -> Period:
    if not frm:
        raise ThingError("Per lo storico serve `from`, l'inizio del periodo.")
    now = (now or datetime.now()).astimezone()
    start = _when(frm, end=False)
    end = min(_when(to, end=True), now) if to else now
    if start >= end:
        raise ThingError("Il periodo è vuoto: `from` deve venire prima di `to` e di adesso.")
    if per in (None, ""):
        per = HOUR if end - start <= HOURLY_UP_TO else DAY
    if per not in PERIODS:
        raise ThingError("`per` è `hour` oppure `day`.")
    oldest = end - timedelta(days=MAX_DAYS[per])
    clipped, start = start < oldest, max(start, oldest)
    local = start.astimezone()
    floor = local.replace(tzinfo=None, minute=0, second=0, microsecond=0)
    if per == DAY:
        floor = floor.replace(hour=0)
    return Period(floor.astimezone(), end, per, clipped)


def _buckets(span: Period) -> List[Tuple[datetime, datetime]]:
    found, start = [], span.start
    while start < span.end:
        if span.per == HOUR:
            # In UTC: il giorno del cambio dell'ora ne ha una in più o in meno
            following = (start.astimezone(timezone.utc) + timedelta(hours=1)).astimezone()
        else:
            following = datetime.combine(start.date() + timedelta(days=1), time()).astimezone()
        found.append((start, min(following, span.end)))
        start = following
    return found


def summarize(samples: List[Tuple[datetime, Optional[float]]], span: Period, state_class: Optional[str]) -> History:
    """`samples`: (da quando, valore) in ordine di tempo; un valore vale fino al campione dopo, None è un buco.

    Di una misura: media pesata sul tempo, minimo e massimo. Di un contatore (`state_class` total o total_increasing):
    quanto è cresciuto; un total_increasing che scende è ripartito da zero."""
    buckets = _buckets(span)
    starts = [start for start, _ in buckets]
    counter = state_class in ("total", "total_increasing")
    rows: Dict[int, Dict[str, float]] = {}
    if counter:
        previous = None
        for when, value in samples:
            if value is None:
                continue
            index = bisect_right(starts, when) - 1
            if previous is not None and 0 <= index and when < span.end:
                grown = value - previous
                if grown < 0 and state_class == "total_increasing":
                    grown = value
                row = rows.setdefault(index, {"change": 0.0})
                row["change"] += grown
            previous = value
        # Un intervallo dopo il primo valore in cui il contatore è rimasto fermo vale zero
        first = next((when for when, value in samples if value is not None), None)
        if first is not None:
            for index in range(max(bisect_right(starts, first) - 1, 0), len(buckets)):
                rows.setdefault(index, {"change": 0.0})
    else:
        weights: Dict[int, List[float]] = {}
        ends = [when for when, _ in samples[1:]] + [span.end]
        for (when, value), until in zip(samples, ends, strict=False):
            if value is None:
                continue
            index = max(bisect_right(starts, when) - 1, 0)
            while index < len(buckets) and buckets[index][0] < until:
                seconds = (min(until, buckets[index][1]) - max(when, buckets[index][0])).total_seconds()
                if seconds > 0:
                    total = weights.setdefault(index, [0.0, 0.0])
                    total[0] += value * seconds
                    total[1] += seconds
                    row = rows.setdefault(index, {"min": value, "max": value})
                    row["min"], row["max"] = min(row["min"], value), max(row["max"], value)
                index += 1
        for index, (weighted, seconds) in weights.items():
            rows[index] = {"min": rows[index]["min"], "mean": weighted / seconds, "max": rows[index]["max"]}
    return History(counter=counter, rows=tuple((starts[i], {k: round(v, 3) for k, v in rows[i].items()})
                                               for i in sorted(rows)))
