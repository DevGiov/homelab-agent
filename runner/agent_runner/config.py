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

from .sandbox_config import ModelConfig, SandboxConfig, parse_model, parse_sandbox

DEFAULT_PATH = "~/.config/agent-runner/config.toml"

TOP_KEYS = {"workspace_root", "data_dir", "token_file", "host", "port", "allow_work", "clis", "limits", "test_commands",
            "projects_repo", "projects_branch", "projects_push", "sandbox", "model"}
CLI_ID_RE = re.compile(r"[a-z][a-z0-9-]{0,30}")
CLI_KEYS = {"name", "wrapper", "output", "resume", "sandbox", "local", "paths"}
CLI_NAME_CAP = 40
OUTPUTS = ("text", "json")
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
class CliSpec:
    """One `[clis.<id>]` table: a CLI the runner can start, and what its wrapper understands."""

    id: str
    name: str
    wrapper: Path
    output: str = "text"  # json: stdout is an object with `result` and `session_id`; text: stdout is the report
    resume: bool = False  # takes --session-id and --resume, so a note can interrupt it
    sandbox: bool = False  # runs in the protected area and may execute commands
    local: bool = False  # the model is at home
    paths: tuple[Path, ...] = ()  # read-only folders to show in the protected area

    @property
    def available(self) -> bool:
        return self.wrapper.is_file() and os.access(self.wrapper, os.X_OK)


@dataclass(frozen=True)
class Config:
    workspace_root: Path
    data_dir: Path
    token_file: Path
    clis: dict[str, CliSpec]  # in configuration order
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
    sandbox: SandboxConfig = SandboxConfig()
    model: ModelConfig | None = None  # of the CLIs with `local`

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


def _absolute(value: object, name: str) -> Path:
    path = _path(value, name)
    if not path.is_absolute():
        raise ConfigError(f"{name} deve essere un percorso assoluto")
    return path


def _flag(table: dict, key: str, name: str) -> bool:
    value = table.get(key, False)
    if not isinstance(value, bool):
        raise ConfigError(f"{name}.{key} deve essere true o false")
    return value


def _cli(cli: str, table: object) -> CliSpec:
    if not CLI_ID_RE.fullmatch(cli):
        raise ConfigError(f"id di CLI non valido: {cli!r} (minuscole, cifre e trattini, inizia con una lettera, "
                          "al massimo 31 caratteri)")
    where = f"clis.{cli}"
    if not isinstance(table, dict):
        raise ConfigError(f"{where} deve essere una tabella")
    unknown = set(table) - CLI_KEYS
    if unknown:
        raise ConfigError(f"chiavi sconosciute in {where}: {', '.join(sorted(unknown))}")
    for key in ("name", "wrapper"):
        if key not in table:
            raise ConfigError(f"manca {where}.{key}")
    name = table["name"]
    if not isinstance(name, str) or not name.strip() or len(name) > CLI_NAME_CAP:
        raise ConfigError(f"{where}.name deve essere un testo da 1 a {CLI_NAME_CAP} caratteri")
    output = table.get("output", "text")
    if output not in OUTPUTS:
        raise ConfigError(f"{where}.output deve essere {' o '.join(OUTPUTS)}")
    resume, sandbox, local = (_flag(table, key, where) for key in ("resume", "sandbox", "local"))
    if local and not sandbox:
        raise ConfigError(f"{where}.local vuole sandbox = true")
    paths = table.get("paths", [])
    if not isinstance(paths, list):
        raise ConfigError(f"{where}.paths deve essere una lista di percorsi")
    return CliSpec(
        id=cli, name=name, wrapper=_absolute(table["wrapper"], f"{where}.wrapper"), output=output, resume=resume,
        sandbox=sandbox, local=local, paths=tuple(_absolute(item, f"{where}.paths") for item in paths),
    )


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
    if "wrappers" in data:
        raise ConfigError("[wrappers] non esiste più: descrivi ogni CLI in una tabella [clis.<id>]")
    unknown = set(data) - TOP_KEYS
    if unknown:
        raise ConfigError(f"chiavi sconosciute: {', '.join(sorted(unknown))}")
    for key in ("workspace_root", "data_dir", "token_file"):
        if key not in data:
            raise ConfigError(f"manca {key}")
    root = _path(data["workspace_root"], "workspace_root").resolve()
    if not root.is_dir():
        raise ConfigError(f"workspace_root non è una cartella: {root}")

    clis_raw = data.get("clis", {})
    if not isinstance(clis_raw, dict) or not clis_raw:
        raise ConfigError("serve almeno una CLI: una tabella [clis.<id>]")
    clis = {cli: _cli(cli, table) for cli, table in clis_raw.items()}
    try:
        sandbox = parse_sandbox(data.get("sandbox", {}))
        model = parse_model(data["model"]) if "model" in data else None
    except ValueError as err:
        raise ConfigError(str(err)) from None
    if model is None and (local := [cli for cli, spec in clis.items() if spec.local]):
        raise ConfigError(f"clis.{local[0]}.local vuole la tabella [model]")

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
        clis=clis,
        sandbox=sandbox,
        model=model,
        host=host,
        port=port,
        allow_work=allow_work,
        projects_repo=projects_repo,
        projects_branch=branch,
        projects_push=push,
        test_commands=test_commands,
        **limits,  # type: ignore[arg-type]
    )
