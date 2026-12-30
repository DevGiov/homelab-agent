"""Aggregazioni delle metriche per la dashboard: riepilogo di una finestra temporale e serie a intervalli."""
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple

from app.llm.llm_errors import TYPE_STOPPED
from app.observability import store
from app.security import audit_log


def percentile(values: List[float], q: float) -> Optional[float]:
    """Percentile per rango più vicino; None se non ci sono valori."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, round(q * (len(ordered) - 1))))]


def rate(tokens: int, ms: int) -> Optional[float]:
    """Token al secondo, None se manca il tempo."""
    return round(tokens * 1000 / ms, 1) if ms else None


def _llm_speeds(calls: Iterable[Dict[str, Any]]) -> Dict[str, Optional[float]]:
    """Velocità di prompt (solo token nuovi, la cache non costa) e di generazione sulle chiamate con i tempi di llama.cpp."""
    timed = [c for c in calls if c["prompt_ms"] is not None]
    new_prompt = sum(c["prompt_tokens"] - c["cached_tokens"] for c in timed)
    prompt_total = sum(c["prompt_tokens"] for c in timed)
    return {
        "prompt_tok_s": rate(new_prompt, sum(c["prompt_ms"] for c in timed)),
        "gen_tok_s": rate(sum(c["completion_tokens"] for c in timed), sum(c["completion_ms"] or 0 for c in timed)),
        "cache_hit_pct": round(100 * sum(c["cached_tokens"] for c in timed) / prompt_total, 1) if prompt_total else None,
    }


def _waits(values: Iterable[Optional[int]]) -> Dict[str, Optional[float]]:
    """Quante attese sono registrate e i loro percentili; le righe senza il dato non contano."""
    known = [v for v in values if v is not None]
    return {"count": len(known), "p50_ms": percentile(known, 0.5), "p95_ms": percentile(known, 0.95)}


def _concurrency(calls: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """Le chiamate con i tempi di llama.cpp partite da sole o con altre in corso, e la velocità di generazione di ognuna."""
    timed = [c for c in calls if c["prompt_ms"] is not None and c["concurrent"] is not None]
    groups = {"alone": [c for c in timed if c["concurrent"] == 0], "together": [c for c in timed if c["concurrent"] > 0]}
    return {name: {"calls": len(rows), "gen_tok_s": _llm_speeds(rows)["gen_tok_s"]} for name, rows in groups.items()}


def _server_errors(calls: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Per provider: gli errori per tipo e, a parte, le chiamate fermate da chi le ha chieste (non sono errori). Le righe
    senza tipo (riuscite, o di prima che si salvasse) non contano."""
    by_provider: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for c in calls:
        if c["error_type"]:
            by_provider[c["provider"] or "?"][c["error_type"]] += 1
    result = []
    for provider, counts in sorted(by_provider.items()):
        kinds = {kind: n for kind, n in counts.items() if kind != TYPE_STOPPED}
        result.append({"provider": provider, "errors": sum(kinds.values()), "kinds": kinds,
                       "stopped": counts.get(TYPE_STOPPED, 0)})
    return result


def _cost(calls: Iterable[Dict[str, Any]]) -> float:
    """Dollari spesi dalle chiamate (costo salvato con ciascuna); le righe di prima del costo valgono zero."""
    return round(sum(c["cost_usd"] or 0.0 for c in calls), 6)


def _fallbacks(calls: Iterable[Dict[str, Any]]) -> Dict[str, int]:
    """Chiamate andate al modello locale invece che al provider scelto, per motivo (`label`, `budget`)."""
    counts: Dict[str, int] = defaultdict(int)
    for c in calls:
        if c["fallback"]:
            counts[c["fallback"]] += 1
    return dict(counts)


def _efforts(calls: Iterable[Dict[str, Any]]) -> Dict[str, int]:
    """Chiamate per controllo di ragionamento inviato (`low`, `budget:8192`, `off`; `-` senza controlli o senza dato)."""
    counts: Dict[str, int] = defaultdict(int)
    for c in calls:
        counts[c.get("effort_sent") or "-"] += 1
    return dict(counts)


def _turns_block(turns: List[Dict[str, Any]]) -> Dict[str, Any]:
    durations = [t["duration_ms"] for t in turns]
    by_status: Dict[str, int] = defaultdict(int)
    by_source: Dict[str, int] = defaultdict(int)
    for t in turns:
        by_status[t["status"]] += 1
        by_source[t["source"]] += 1
    return {
        "total": len(turns),
        "by_status": dict(by_status),
        "by_source": dict(by_source),
        "p50_ms": percentile(durations, 0.5),
        "p95_ms": percentile(durations, 0.95),
        "max_ms": max(durations) if durations else None,
        "tool_calls": sum(t["tool_calls"] for t in turns),
        "tool_errors": sum(t["tool_errors"] for t in turns),
        "first_answer": _waits(t["first_answer_ms"] for t in turns),
    }


def _health_block(samples: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    by_service: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for s in samples:
        by_service[s["service"]].append(s)
    result = []
    for service, rows in sorted(by_service.items()):
        last = rows[-1]
        latencies = [r["latency_ms"] for r in rows if r["ok"] and r["latency_ms"] is not None]
        result.append(
            {
                "service": service,
                "samples": len(rows),
                "uptime_pct": round(100 * sum(r["ok"] for r in rows) / len(rows), 1),
                "ok": bool(last["ok"]),
                "last_error": last["error"],
                "last_checked": last["ts"],
                "avg_latency_ms": round(sum(latencies) / len(latencies)) if latencies else None,
            }
        )
    return result


def summary(hours: float) -> Dict[str, Any]:
    since = store.since_iso(hours)
    turns = store.select("SELECT * FROM turns WHERE ts >= ? ORDER BY ts", (since,))
    calls = store.select("SELECT * FROM llm_calls WHERE ts >= ? ORDER BY ts", (since,))
    samples = store.select("SELECT * FROM health_samples WHERE ts >= ? ORDER BY ts", (since,))

    by_model: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
    for c in calls:
        by_model[(c["provider"] or "?", c["model"] or "?")].append(c)
    models = [
        {
            "provider": provider,
            "model": model,
            "calls": len(rows),
            "errors": sum(1 for r in rows if r["error"]),
            "p50_ms": percentile([r["duration_ms"] for r in rows], 0.5),
            "completion_tokens": sum(r["completion_tokens"] for r in rows),
            "cost_usd": _cost(rows),
            **_llm_speeds(rows),
            **_concurrency(rows),
        }
        for (provider, model), rows in sorted(by_model.items(), key=lambda item: (-len(item[1]), item[0]))
    ]

    by_role: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for c in calls:
        by_role[c["role"] or "?"].append(c)
    roles = [
        {
            "role": role,
            "calls": len(rows),
            "errors": sum(1 for r in rows if r["error"]),
            "prompt_tokens": sum(r["prompt_tokens"] for r in rows),
            "cached_tokens": sum(r["cached_tokens"] for r in rows),
            "completion_tokens": sum(r["completion_tokens"] for r in rows),
            "reasoning_tokens": sum(r.get("reasoning_tokens") or 0 for r in rows),
            "p50_ms": percentile([r["duration_ms"] for r in rows], 0.5),
            "cost_usd": _cost(rows),
            "fallbacks": _fallbacks(rows),
            "efforts": _efforts(rows),
            **_llm_speeds(rows),
        }
        for role, rows in sorted(by_role.items(), key=lambda item: -len(item[1]))
    ]

    return {
        "window_hours": hours,
        "turns": _turns_block(turns),
        "llm": {
            "calls": len(calls),
            "errors": sum(1 for c in calls if c["error"]),
            "prompt_tokens": sum(c["prompt_tokens"] for c in calls),
            "cached_tokens": sum(c["cached_tokens"] for c in calls),
            "completion_tokens": sum(c["completion_tokens"] for c in calls),
            "cost_usd": _cost(calls),
            "fallbacks": _fallbacks(calls),
            **_llm_speeds(calls),
            "first_token": _waits(c["first_token_ms"] for c in calls),
            "cold_starts": _waits(c["load_ms"] for c in calls),
        },
        "server_errors": _server_errors(calls),
        "models": models,
        "roles": roles,
        "tools": audit_log.tool_stats(since)[:15],
        "health": _health_block(samples),
    }


def _bucket_index(ts: str, start: datetime, size: timedelta, count: int) -> int:
    return min(count - 1, max(0, int((datetime.fromisoformat(ts) - start) / size)))


def timeseries(hours: float, buckets: int) -> Dict[str, Any]:
    """Turni, chiamate LLM e salute dei servizi in `buckets` intervalli uguali sulla finestra."""
    end = datetime.now(timezone.utc)
    start = end - timedelta(hours=hours)
    size = (end - start) / buckets
    since = start.isoformat()

    turn_groups: List[List[Dict[str, Any]]] = [[] for _ in range(buckets)]
    for t in store.select("SELECT * FROM turns WHERE ts >= ?", (since,)):
        turn_groups[_bucket_index(t["ts"], start, size, buckets)].append(t)
    call_groups: List[List[Dict[str, Any]]] = [[] for _ in range(buckets)]
    for c in store.select("SELECT * FROM llm_calls WHERE ts >= ?", (since,)):
        call_groups[_bucket_index(c["ts"], start, size, buckets)].append(c)

    health: Dict[str, List[Dict[str, Any]]] = {}
    for s in store.select("SELECT * FROM health_samples WHERE ts >= ?", (since,)):
        series = health.setdefault(s["service"], [{"samples": 0, "ok": 0, "latency": []} for _ in range(buckets)])
        point = series[_bucket_index(s["ts"], start, size, buckets)]
        point["samples"] += 1
        point["ok"] += s["ok"]
        if s["ok"] and s["latency_ms"] is not None:
            point["latency"].append(s["latency_ms"])

    points = []
    for i in range(buckets):
        turns, calls = turn_groups[i], call_groups[i]
        points.append(
            {
                "start": (start + size * i).isoformat(),
                "turns": len(turns),
                "errors": sum(1 for t in turns if t["status"] == "error"),
                "stopped": sum(1 for t in turns if t["status"] == "stopped"),
                "p50_ms": percentile([t["duration_ms"] for t in turns], 0.5),
                "tool_errors": sum(t["tool_errors"] for t in turns),
                "llm_calls": len(calls),
                "cost_usd": _cost(calls),
                **_llm_speeds(calls),
            }
        )
    return {
        "window_hours": hours,
        "bucket_minutes": round(size.total_seconds() / 60, 1),
        "points": points,
        "health": {
            service: [
                {
                    "uptime_pct": round(100 * p["ok"] / p["samples"], 1) if p["samples"] else None,
                    "avg_latency_ms": round(sum(p["latency"]) / len(p["latency"])) if p["latency"] else None,
                }
                for p in series
            ]
            for service, series in sorted(health.items())
        },
    }
