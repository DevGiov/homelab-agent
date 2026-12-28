"""Which model of the local server a job of a CLI with `local` uses (docs/tasks/T7_4_CONTRACT.md, 4.1).

The server (llama-swap, OpenAI compatible) keeps one large model loaded at a time: a job that asks for another one unloads
the model somebody may be talking to. So, unless the job asks for a model, it takes the loaded one.
"""
from __future__ import annotations

import asyncio
import dataclasses
import logging
import re

import httpx

from .sandbox_config import ModelConfig

log = logging.getLogger("agent_runner")

TIMEOUT = 3.0  # for each of the two readings: a server that is slower counts as one that does not say
LOADED_STATES = ("ready", "starting")  # in the order a job prefers them


class Unusable(Exception):
    """The model a job asks for cannot be used: the HTTP status and the code of the refusal."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code = status, code


@dataclasses.dataclass(frozen=True)
class Server:
    """What the server says: its list of models by name (None: it could not be read) and those loaded now."""

    listed: dict[str, dict] | None
    loaded: tuple[str, ...]
    windows: dict[str, int] = dataclasses.field(default_factory=dict)  # of the loaded ones, from their command line


async def _get(client: httpx.AsyncClient, url: str) -> object:
    try:
        async with asyncio.timeout(TIMEOUT):  # the whole answer, not each piece of it
            answer = await client.get(url)
        return answer.json() if answer.status_code == 200 else None
    except (httpx.HTTPError, TimeoutError, ValueError, RecursionError) as err:
        log.info("%s: %s", url, type(err).__name__)
        return None


def _listed(said: object) -> dict[str, dict] | None:
    entries = said.get("data") if isinstance(said, dict) else None
    if not isinstance(entries, list):
        return None
    return {entry["id"]: entry for entry in entries
            if isinstance(entry, dict) and isinstance(entry.get("id"), str) and _here(entry)}


def _here(entry: dict) -> bool:
    """Not a model llama-swap forwards to somebody else (`peer`): a local CLI may work on private data."""
    said: object = entry
    for key in ("meta", "llamaswap"):
        said = said.get(key) if isinstance(said, dict) else None
    return not isinstance(said, dict) or (said.get("type") in (None, "model") and "peerID" not in said)


def _running(said: object) -> list[dict]:
    """`running` of llama-swap: the models loaded or loading, the ready ones first. Another server has no such route, and
    then nothing is known to be loaded."""
    running = said.get("running") if isinstance(said, dict) else None
    found = [entry for entry in running if isinstance(entry, dict) and isinstance(entry.get("model"), str)
             and entry.get("state") in LOADED_STATES] if isinstance(running, list) else []
    return sorted(found, key=lambda entry: LOADED_STATES.index(entry["state"]))


def _option(command: str, *names: str) -> int | None:
    found = re.findall(rf"(?:^|\s)(?:{'|'.join(names)})[\s=]+(\d{{1,9}})(?=\s|$)", command)
    return int(found[-1]) if found else None


def window_of(command: object) -> int | None:
    """The window of one request to a `llama-server`, from the command it was started with: most profiles do not declare it
    in the list. The context is shared among the parallel requests. None: not said, or left to the model."""
    if not isinstance(command, str):
        return None
    context, parallel = _option(command, "-c", "--ctx-size"), _option(command, "-np", "--parallel")
    return (context // max(1, parallel or 1)) or None if context else None


async def ask(config: ModelConfig) -> Server:
    root = config.url.removesuffix("/v1")  # `running` belongs to llama-swap, not to the OpenAI API
    async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=False, trust_env=False) as client:
        listed, running = await asyncio.gather(_get(client, config.url + "/models"), _get(client, root + "/running"))
    loaded = _running(running)
    windows = {entry["model"]: window for entry in loaded if (window := window_of(entry.get("cmd")))}
    return Server(_listed(listed), tuple(entry["model"] for entry in loaded), windows)


def resident(entry: dict) -> bool:
    """A small model that stays loaded beside the main one (embeddings, titles, voice): loading it unloads nothing, and it
    is not the one the user is talking to. The rule of the agent (`declared_persistent` in backend/app/llm/providers.py):
    `meta.llamaswap.watchdog.persistent` is true. A model with a card of its own (`watchdog.gpu`) is one of these too."""
    node: object = entry
    for key in ("meta", "llamaswap", "watchdog"):
        node = node.get(key) if isinstance(node, dict) else None
    return isinstance(node, dict) and (node.get("persistent") is True or bool(node.get("gpu")))


def context_of(config: ModelConfig, server: Server, name: str) -> int | None:
    """The context window the server declares for `name`; else the one it was started with, if it is loaded; else the
    configured one, which speaks of the configured model only. None: not known."""
    entry = (server.listed or {}).get(name, {})
    for key in ("context_length", "context_window"):
        value = entry.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            return value
    return server.windows.get(name) or (config.context if name == config.name else None)


def fits(config: ModelConfig, server: Server, name: str) -> bool:
    """A model of the list a job may ask for: not resident, and no window that is known to be too small."""
    context = context_of(config, server, name)
    return not resident((server.listed or {}).get(name, {})) and (context is None or context >= config.min_context)


def in_use(server: Server) -> str | None:
    """The main model loaded now: the one that loading another would unload."""
    return next((name for name in server.loaded if not resident((server.listed or {}).get(name, {}))), None)


def followed(config: ModelConfig, server: Server) -> str:
    """The model of a job that does not ask for one: the loaded one if `follow_loaded` and it can be used (in the list, not
    resident, a known window of at least `min_context`), else the configured one. With two that fit, the configured one."""
    if config.follow_loaded and server.listed is not None:
        usable = [name for name in server.loaded if name in server.listed and fits(config, server, name)
                  and context_of(config, server, name) is not None]
        if usable:
            return config.name if config.name in usable else usable[0]
    return config.name


def check(config: ModelConfig, server: Server, name: str) -> None:
    """Refuse a model a job cannot ask for. The configured one is always accepted, even while the server does not answer."""
    if name == config.name:
        return
    if server.listed is None:
        raise Unusable(503, "models_unavailable", "il server dei modelli non risponde: non posso controllare il modello")
    if name not in server.listed:
        raise Unusable(422, "unknown_model", f"il server non ha il modello {name}")
    if not fits(config, server, name):
        raise Unusable(422, "model_not_usable", f"il modello {name} non è adatto a un lavoro: è uno di servizio, o ha "
                                                f"meno di {config.min_context} token di contesto")


async def choose(config: ModelConfig, requested: str | None) -> ModelConfig:
    """The `[model]` of one job: its name, its window (`min_context` when nobody says it) and an answer of at most a
    quarter of the window."""
    server = await ask(config)
    name = requested or followed(config, server)
    context = context_of(config, server, name) or config.min_context
    return dataclasses.replace(config, name=name, context=context, max_output=min(config.max_output, max(1, context // 4)))


def offered(config: ModelConfig, server: Server) -> dict:
    """`GET /models`: the models a job may ask for, the loaded ones first; the one a job takes without asking (`default`) and
    the main one loaded now (`in_use`)."""
    names = [name for name in server.listed or {} if name == config.name or fits(config, server, name)]
    models = [{"name": name, "context": context_of(config, server, name) or config.min_context,
               "loaded": name in server.loaded, "configured": name == config.name} for name in names]
    return {"models": sorted(models, key=lambda model: not model["loaded"]), "default": followed(config, server),
            "in_use": in_use(server)}
