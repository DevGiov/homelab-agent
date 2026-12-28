"""The `[sandbox]` and `[model]` tables of the configuration (docs/tasks/T7_4_CONTRACT.md, 4)."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

DEFAULT_DOMAINS = ("pypi.org", "files.pythonhosted.org", "registry.npmjs.org")
_DOMAIN = re.compile(r"(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")
_URL = re.compile(r"https?://[^\s/?#@]+(/[^\s?#]*)?")


@dataclass(frozen=True)
class SandboxConfig:
    memory_mib: int = 2048
    max_processes: int = 512
    domains: tuple[str, ...] = DEFAULT_DOMAINS
    paths: tuple[Path, ...] = ()


@dataclass(frozen=True)
class ModelConfig:
    url: str
    name: str
    context: int
    max_output: int
    follow_loaded: bool = True  # a job takes the model the server has loaded now, if it can use it
    min_context: int = 32768  # under this a loaded model is not taken


def _table(raw: object, name: str, known: tuple[str, ...]) -> dict:
    if not isinstance(raw, dict):
        raise ValueError(f"{name} deve essere una tabella")
    if unknown := set(raw) - set(known):
        raise ValueError(f"[{name}]: chiavi sconosciute: {', '.join(sorted(unknown))}")
    return raw


def _positive(raw: dict, table: str, key: str, default: int | None = None) -> int:
    value = raw.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{table}.{key} deve essere un intero positivo")
    return value


def parse_sandbox(raw: object) -> SandboxConfig:
    data = _table(raw, "sandbox", ("memory_mib", "max_processes", "domains", "paths"))
    domains = data.get("domains", list(DEFAULT_DOMAINS))
    if not isinstance(domains, list) or not all(isinstance(d, str) and _DOMAIN.fullmatch(d) for d in domains):
        raise ValueError("sandbox.domains deve essere una lista di nomi di host completi, in minuscolo, senza caratteri jolly")
    paths = data.get("paths", [])
    if not isinstance(paths, list) or not all(isinstance(p, str) and p for p in paths):
        raise ValueError("sandbox.paths deve essere una lista di percorsi")
    return SandboxConfig(
        memory_mib=_positive(data, "sandbox", "memory_mib", SandboxConfig.memory_mib),
        max_processes=_positive(data, "sandbox", "max_processes", SandboxConfig.max_processes),
        domains=tuple(domains), paths=tuple(Path(p).expanduser() for p in paths),
    )


def parse_model(raw: object) -> ModelConfig:
    data = _table(raw, "model", ("url", "name", "context", "max_output", "follow_loaded", "min_context"))
    url, name = data.get("url"), data.get("name")
    if not isinstance(url, str) or not _URL.fullmatch(url):
        raise ValueError("model.url deve essere l'indirizzo http(s) del server, con il suo percorso (per esempio .../v1)")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("manca model.name")
    follow = data.get("follow_loaded", ModelConfig.follow_loaded)
    if not isinstance(follow, bool):
        raise ValueError("model.follow_loaded deve essere true o false")
    return ModelConfig(url.rstrip("/"), name.strip(), _positive(data, "model", "context"), _positive(data, "model", "max_output", 32000),
                       follow, _positive(data, "model", "min_context", ModelConfig.min_context))
