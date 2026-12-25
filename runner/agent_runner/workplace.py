"""Where the commands of one job run. The commands of a CLI with `sandbox`, and every test command, run in the protected
area (docs/tasks/T7_4_CONTRACT.md); a CLI that only edits files runs as it is, with the limits of its wrapper.
"""
from __future__ import annotations

import asyncio
import hashlib
import shutil
from collections.abc import Callable
from pathlib import Path

from . import gateway, sandbox
from .config import Config

AREAS, CACHES = "areas", "cache"


class Workplace:
    """`git_dir` is the folder of the worktree in the repository's `.git`. `tell` receives a line for the events of the job. Open it before the first command, close it when the job ends."""

    def __init__(self, config: Config, job: dict, worktree: Path, git_dir: Path, tell: Callable[[str], None]) -> None:
        self.job_id = job["id"]
        self.spec = config.clis[job["cli"]]
        self.count = 0
        self.unit: str | None = None  # the scope of the last command
        self.area: sandbox.Area | None = None
        if not self.spec.sandbox and not job["test_command"]:
            return
        offline = bool(job["offline"])
        model = config.model if self.spec.local else None
        read_only = [self.spec.wrapper] if self.spec.sandbox else []
        if job["project"] and config.projects_repo:
            read_only.append(config.projects_repo / job["project"])
        folder = config.data_dir / AREAS / self.job_id
        # A private job must leave nothing behind that a later one, with a network, could read
        cache = None if offline else config.data_dir / CACHES / hashlib.sha256(job["repo"].encode()).hexdigest()[:16]
        env = {"MODEL_URL": sandbox.MODEL_URL, "MODEL_NAME": model.name, "MODEL_CONTEXT": str(model.context),
               "MODEL_MAX_OUTPUT": str(model.max_output)} if model else {}
        self.area = sandbox.Area(config.sandbox, folder, worktree, git_dir.parents[1], cache=cache,
                                 programs=(*self.spec.paths, *config.sandbox.paths), read_only=tuple(read_only), env=env)
        self.gateway = gateway.Gateway(self.area.run, model, () if offline else config.sandbox.domains, tell)

    async def open(self) -> None:
        if self.area:
            await asyncio.to_thread(self.area.prepare)
            await self.gateway.open()

    async def close(self) -> None:
        if self.area:
            await self.settle()
            await self.gateway.close()
            await asyncio.to_thread(self.area.remove)

    def _inside(self, command: list[str]) -> list[str]:
        assert self.area
        self.count += 1
        self.unit = f"agent-job-{self.job_id}-{self.count}.scope"
        return self.area.argv(command, self.unit)

    def wrapper(self, command: list[str]) -> list[str]:
        return self._inside(command) if self.spec.sandbox else command

    def tests(self, command: list[str]) -> list[str]:
        return self._inside(command)

    async def settle(self) -> None:
        """After a command: nobody it started is left, so what follows finds the worktree still."""
        if self.unit:
            await asyncio.to_thread(sandbox.stop_scope, self.unit)
            self.unit = None


def why_not(config: Config) -> str | None:
    """Why this configuration cannot work on this machine, or None."""
    if config.test_commands or any(spec.sandbox for spec in config.clis.values()):
        if reason := sandbox.check():
            return f"l'area protetta non si apre ({reason}): serve per le CLI con sandbox = true e per i test_commands"
    return None


def leftovers(config: Config) -> None:
    """Remove the areas of the jobs that a stop of the runner has cut."""
    sandbox.remove_tree(config.data_dir / AREAS)


def free_mib(config: Config) -> int:
    return shutil.disk_usage(config.data_dir).free // 2**20
