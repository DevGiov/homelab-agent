"""Runner configuration, read from a TOML file.

The path comes from `AGENT_RUNNER_CONFIG`, default `~/.config/agent-runner/config.toml`.
The caps here are hard: a request can only ask for less.
"""
from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_PATH = "~/.config/agent-runner/config.toml"
CLIS = ("claude", "agy", "grok")

TOP_KEYS = {"workspace_root", "data_dir", "token_file", "host", "port", "allow_work", "wrappers", "limits", "test_commands",
            "projects_repo", "projects_branch", "projects_push"}
LIMIT_DEFAULTS: dict[str, int | float] = {
    "max_parallel_total": 2,
    "max_parallel_per_cli": 1,
    "max_jobs_per_day_per_cli": 10,
    "max_minutes_per_job": 45,
    "stop_grace_seconds": 10,
    "test_timeout_seconds": 900,
    "projects_max_file_kib": 512,
}
BRANCH_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,99}")


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Config:
    workspace_root: Path
    data_dir: Path
    token_file: Path
    wrappers: dict[str, Path]
    host: str = "127.0.0.1"
    port: int = 8095
    max_parallel_total: int = 2
    max_parallel_per_cli: int = 1
    max_jobs_per_day_per_cli: int = 10
    max_minutes_per_job: int = 45
    stop_grace_seconds: float = 10
    test_timeout_seconds: int = 900
    projects_max_file_kib: int = 512
    projects_repo: Path | None = None
    projects_branch: str = "main"
    projects_push: bool = True
    allow_work: tuple[Path, ...] = ()
    test_commands: dict[Path, tuple[tuple[str, ...], ...]] = field(default_factory=dict)

    @property
    def runs_dir(self) -> Path:
        return self.data_dir / "runs"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "runner.sqlite3"

    def read_token(self) -> str:
        try:
            token = self.token_file.read_text(encoding="utf-8").strip()
        except OSError as err:
            raise ConfigError(f"token_file non leggibile: {self.token_file} ({err.strerror})") from err
        if len(token) < 16:
            raise ConfigError("il token in token_file deve avere almeno 16 caratteri")
        return token


def _path(value: object, name: str) -> Path:
    if not isinstance(value, str) or not value:
        raise ConfigError(f"{name} deve essere un percorso")
    return Path(value).expanduser()


def _repo_path(root: Path, value: object, name: str) -> Path:
    path = _path(value, name)
    return (path if path.is_absolute() else root / path).resolve()


def load(path: str | os.PathLike[str] | None = None) -> Config:
    source = Path(path or os.environ.get("AGENT_RUNNER_CONFIG") or DEFAULT_PATH).expanduser()
    try:
        data = tomllib.loads(source.read_text(encoding="utf-8"))
    except OSError as err:
        raise ConfigError(f"configurazione non leggibile: {source} ({err.strerror})") from err
    except tomllib.TOMLDecodeError as err:
        raise ConfigError(f"{source}: {err}") from err
    return parse(data)


def parse(data: dict) -> Config:
    unknown = set(data) - TOP_KEYS
    if unknown:
        raise ConfigError(f"chiavi sconosciute: {', '.join(sorted(unknown))}")
    for key in ("workspace_root", "data_dir", "token_file"):
        if key not in data:
            raise ConfigError(f"manca {key}")
    root = _path(data["workspace_root"], "workspace_root").resolve()
    if not root.is_dir():
        raise ConfigError(f"workspace_root non è una cartella: {root}")

    wrappers_raw = data.get("wrappers", {})
    if not isinstance(wrappers_raw, dict) or not wrappers_raw:
        raise ConfigError("wrappers deve indicare almeno una CLI")
    wrappers: dict[str, Path] = {}
    for cli, value in wrappers_raw.items():
        if cli not in CLIS:
            raise ConfigError(f"wrapper per una CLI sconosciuta: {cli} (ammesse: {', '.join(CLIS)})")
        wrappers[cli] = _path(value, f"wrappers.{cli}")

    limits_raw = data.get("limits", {})
    if not isinstance(limits_raw, dict):
        raise ConfigError("limits deve essere una tabella")
    unknown = set(limits_raw) - set(LIMIT_DEFAULTS)
    if unknown:
        raise ConfigError(f"limiti sconosciuti: {', '.join(sorted(unknown))}")
    limits: dict[str, int | float] = {}
    for key, default in LIMIT_DEFAULTS.items():
        value = limits_raw.get(key, default)
        if isinstance(value, bool) or not isinstance(value, int | float) or value <= 0:
            raise ConfigError(f"limits.{key} deve essere un numero positivo")
        if key != "stop_grace_seconds" and not isinstance(value, int):
            raise ConfigError(f"limits.{key} deve essere un intero")
        limits[key] = value

    allow_raw = data.get("allow_work", [])
    if not isinstance(allow_raw, list):
        raise ConfigError("allow_work deve essere una lista di percorsi")
    allow_work = tuple(_repo_path(root, item, "allow_work") for item in allow_raw)

    tests_raw = data.get("test_commands", {})
    if not isinstance(tests_raw, dict):
        raise ConfigError("test_commands deve essere una tabella repository → lista di comandi")
    test_commands: dict[Path, tuple[tuple[str, ...], ...]] = {}
    for repo, commands in tests_raw.items():
        ok = isinstance(commands, list) and all(
            isinstance(cmd, list) and cmd and all(isinstance(part, str) and part for part in cmd) for cmd in commands
        )
        if not ok:
            raise ConfigError(f"test_commands.{repo}: serve una lista di comandi, ognuno una lista di stringhe (argv)")
        test_commands[_repo_path(root, repo, "test_commands")] = tuple(tuple(cmd) for cmd in commands)

    projects_repo = None
    if "projects_repo" in data:
        projects_repo = _repo_path(root, data["projects_repo"], "projects_repo")
        work = (root / "work").resolve()
        if root not in projects_repo.parents:
            raise ConfigError("projects_repo deve stare dentro workspace_root")
        if projects_repo == work or work in projects_repo.parents:
            raise ConfigError("projects_repo non può stare sotto work/")
        if not (projects_repo / ".git").exists():
            raise ConfigError(f"projects_repo non è la radice di un repository git: {projects_repo}")
    branch = data.get("projects_branch", "main")
    if not isinstance(branch, str) or not BRANCH_RE.fullmatch(branch) or ".." in branch or branch.endswith((".lock", "/", ".")):
        raise ConfigError("projects_branch deve essere il nome di un ramo")
    push = data.get("projects_push", True)
    if not isinstance(push, bool):
        raise ConfigError("projects_push deve essere true o false")

    host = data.get("host", "127.0.0.1")
    port = data.get("port", 8095)
    if not isinstance(host, str) or not host:
        raise ConfigError("host deve essere una stringa")
    if isinstance(port, bool) or not isinstance(port, int) or not 0 < port < 65536:
        raise ConfigError("port deve essere una porta valida")

    return Config(
        workspace_root=root,
        data_dir=_path(data["data_dir"], "data_dir").resolve(),
        token_file=_path(data["token_file"], "token_file"),
        wrappers=wrappers,
        host=host,
        port=port,
        allow_work=allow_work,
        projects_repo=projects_repo,
        projects_branch=branch,
        projects_push=push,
        test_commands=test_commands,
        **limits,  # type: ignore[arg-type]
    )
