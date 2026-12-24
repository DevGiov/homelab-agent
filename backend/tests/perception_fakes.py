"""Attrezzi dei test della percezione: un provider locale finto (nessun modello vero) e osservazioni inventate."""
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List

from app.agent import background_gate, llm_calls
from app.core import runtime_settings as rs
from app.core.config import settings
from app.llm import providers
from app.llm.providers import LLMProvider
from app.perception import limits, pipeline, store
from app.security.flows import Label
from app.tasks import gate as task_gate

SMALL, BIG, DEFAULT = "piccolo", "grande", "predefinito"
T0 = datetime(2026, 10, 15, 16, 0, tzinfo=timezone.utc)  # un giovedì, le 18:00 a Roma
WINDOW = (limits.MAX_PAST, limits.MAX_FUTURE)  # la finestra vera sull'ora del server


class FakeProvider(LLMProvider):
    def __init__(self, name: str, clearance: Label, calls: List[Dict[str, Any]]):
        self.name, self.clearance, self.default_model = name, clearance, DEFAULT
        self.base_url = "http://localhost:1/v1"
        self.calls = calls
        self.gate_answer: Any = None
        self.extract_answer: Any = None
        self.suggest_answer: Any = None

    def chat(self, messages, *, tag, role, model=None, **kwargs):
        self.calls.append({"provider": self.name, "role": role, "model": model or self.default_model, "tag": tag,
                           "system": messages[0]["content"], "prompt": messages[-1]["content"],
                           "background": task_gate.background_var.get() is not None})
        return super().chat(messages, tag=tag, role=role, model=model, **kwargs)

    def _chat(self, messages, **kwargs):
        prompt = messages[-1]["content"]
        if "Appunti aperti:" in prompt:
            answer = self.suggest_answer if self.suggest_answer is not None else no_groups
        else:
            answer = self.gate_answer if "ATTUALE:" in prompt else self.extract_answer
            if answer is None:
                answer = keep_all if "ATTUALE:" in prompt else no_proposals
        if callable(answer):
            answer = answer(prompt)
        self.calls[-1]["background_calls"] = task_gate.GATE._background_calls
        if isinstance(answer, dict) and "error" in answer:
            return {"content": "", "reasoning_content": "", "metrics": {}, "error": answer["error"]}
        content = answer if isinstance(answer, str) else json.dumps(answer, ensure_ascii=False)
        return {"content": content, "reasoning_content": "", "metrics": {}}

    def health(self) -> bool:
        return True

    def list_models(self) -> List[str]:
        return [DEFAULT, SMALL, BIG]


def keep_all(prompt: str):
    return {"categories": ["task"]}


def no_proposals(prompt: str):
    return {"proposals": []}


def no_groups(prompt: str):
    return {"groups": []}


def current_sentence(prompt: str) -> str:
    return prompt.split("ATTUALE:")[1]


def proposal(**fields) -> Dict[str, Any]:
    return {"type": "task", "title": "Comprare il caffè", "details": "", "quote": "comprare il caffè", "date_said": "",
            "date": "", "reason": "lo ha detto", "same_as": "", **fields}


def proposing(*items):
    return lambda prompt: {"proposals": list(items)}


def obs(id_: str, text: str = "devo comprare il caffè", *, minutes: float = 0, source: str = "cucina-1",
        kind: str = "speech", **fields) -> Dict[str, Any]:
    return {"id": id_, "source_id": source, "at": (T0 + timedelta(minutes=minutes)).isoformat(), "kind": kind,
            "text": text, "requested": True, **fields}


def db_bytes() -> bytes:
    return Path(settings.perception_db_path).read_bytes()


def rows(sql: str, *params) -> List[Dict[str, Any]]:
    with store.connect() as conn:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]


def drain(now=None, limit: int = 500) -> int:
    steps = 0
    while steps < limit and pipeline.process_next(now):
        steps += 1
    return steps


def setup(monkeypatch):
    """Archivio vuoto, percezione accesa, un provider locale finto come ripiego e un cloud finto come predefinito (con
    livello `private`: anche così la percezione non lo deve chiamare). Restituisce (locale, cloud, chiamate)."""
    Path(settings.perception_db_path).unlink(missing_ok=True)
    store.init_db()
    rs.init_db()
    rs.reset("perception")
    rs.update("perception", {"fields": {"enabled": True}})
    calls: List[Dict[str, Any]] = []
    local = FakeProvider("fake-locale", Label.PRIVATE, calls)
    cloud = FakeProvider("fake-cloud", Label.PRIVATE, calls)
    providers._ensure_loaded()
    providers.register_provider(local)
    providers.register_provider(cloud)
    providers.set_provider_settings("fake-cloud", "fake-locale")
    # Le osservazioni dei test sono di un giorno fisso: la finestra sull'ora del server si allarga (i suoi test la rimettono)
    monkeypatch.setattr(limits, "MAX_PAST", timedelta(days=36500))
    monkeypatch.setattr(limits, "MAX_FUTURE", timedelta(days=36500))
    monkeypatch.setattr(task_gate, "GATE", task_gate.PriorityGate(grace_seconds=0))
    monkeypatch.setattr(background_gate, "active_turns", lambda: 0)
    llm_calls._role_listing.clear()
    limits.reset()
    pipeline._recent.clear()
    pipeline._blocked_since = None
    pipeline._stop.clear()
    return local, cloud, calls


def teardown():
    pipeline._recent.clear()
    llm_calls._role_listing.clear()
    rs.reset("perception")


def gate_prompts(calls) -> List[str]:
    return [c["prompt"] for c in calls if "ATTUALE:" in c["prompt"]]


def extract_prompts(calls) -> List[str]:
    return [c["prompt"] for c in calls if "Righe ascoltate" in c["prompt"]]


def quoted_ids(prompt: str) -> List[str]:
    return re.findall(r"frase-(\d+)", prompt)
