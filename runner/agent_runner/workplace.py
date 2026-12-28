"""Where the commands of one job run. The commands of a CLI with `sandbox`, and every test command, run in the protected
area (docs/tasks/T7_4_CONTRACT.md); a CLI that only edits files runs as it is, with the limits of its wrapper. In both cases
git reads the worktree in an area of its own (`harvest`).
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
import os
import subprocess
from collections.abc import Callable
from pathlib import Path

from . import gateway, harvest, sandbox
from .config import Config
from .sandbox_config import ModelConfig

log = logging.getLogger("agent_runner")

AREAS, CACHES = "areas", "cache"
CACHE_CAP_MIB = 2048  # the downloads of a repository: over this they are thrown away


class Workplace:
    """`git_file` is the `.git` of the new worktree. `tell` receives a line for the events of the job. `model` is the one chosen
    for this job, None for a CLI that is not `local`. Open it before the first command, close it when the job ends."""

    def __init__(self, config: Config, job: dict, worktree: Path, git_file: str, tell: Callable[[str], None],
                 model: ModelConfig | None = None) -> None:
        self.config, self.worktree, self.git_file = config, worktree, git_file
        self.job_id = job["id"]
        self.spec = config.clis[job["cli"]]
        self.folder = config.data_dir / AREAS / self.job_id
        self.count = 0
        self.unit: str | None = None  # the scope of the last command
        offline = bool(job["offline"])
        read_only = [self.spec.wrapper] if self.spec.sandbox else []
        project = config.projects_repo / job["project"] if job["project"] and config.projects_repo else None
        if project:
            read_only.append(project)
        # A private job must leave nothing behind that a later one, with a network, could read
        cache = None if offline else config.data_dir / CACHES / hashlib.sha256(job["repo"].encode()).hexdigest()[:16]
        env = {"MODEL_URL": sandbox.MODEL_URL, "MODEL_NAME": model.name, "MODEL_CONTEXT": str(model.context),
               "MODEL_MAX_OUTPUT": str(model.max_output)} if model else {}
        if project:  # the brief says where it is in the workspace, and a job works in a copy of its repository somewhere else
            env["PROJECT_DIR"] = str(project)
        self.area = sandbox.Area(config.sandbox, self.folder / "job", worktree, git_file, cache=cache,
                                 programs=(*self.spec.paths, *config.sandbox.paths), read_only=tuple(read_only), env=env)
        # A home and a PATH the job has never touched, and no way out
        self.collector = sandbox.Area(config.sandbox, self.folder / "git", worktree, git_file)
        self.gateway = gateway.Gateway(self.area.run, model, () if offline else config.sandbox.domains, tell)

    async def open(self) -> None:
        await asyncio.to_thread(self.area.prepare)
        await asyncio.to_thread(self.collector.prepare)
        await self.gateway.open()

    async def warm(self) -> None:
        await self.gateway.warm()

    async def close(self) -> None:
        try:
            await self.settle()
        finally:
            try:
                await self.gateway.close()
            finally:
                await asyncio.to_thread(self._clear)

    def _clear(self) -> None:
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            sandbox.remove_tree(self.folder)
        if self.area.cache:
            trim(self.area.cache)

    def _inside(self, area: sandbox.Area, command: list[str]) -> list[str]:
        self.count += 1
        self.unit = f"agent-job-{self.job_id}-{self.count}.scope"
        return area.argv(command, self.unit)

    def wrapper(self, command: list[str]) -> list[str]:
        return self._inside(self.area, command) if self.spec.sandbox else command

    def tests(self, command: list[str]) -> list[str]:
        return self._inside(self.area, command)

    def collect(self, base_sha: str, message: str) -> list[str]:
        """The command that turns the worktree into a commit."""
        return self._inside(self.collector, [sandbox.PYTHON, f"{sandbox.RUN}/collect.py", self._request(f"{sandbox.HOME}/git", base_sha, message)])

    def _request(self, scratch: str, base_sha: str, message: str) -> str:
        return harvest.request(self.worktree, sandbox.repository_of(self.git_file), sandbox.admin_of(self.git_file),
                               scratch, base_sha, message)

    async def settle(self) -> None:
        """After a command: nobody it started is left."""
        if self.unit:
            unit, self.unit = self.unit, None
            try:
                await asyncio.to_thread(sandbox.stop_scope, unit)
            except subprocess.SubprocessError:
                log.warning("lo scope %s non si ferma", unit)


def why_not(config: Config) -> str | None:
    """Why the runner cannot work on this machine, or None."""
    if reason := sandbox.check():
        return f"l'area protetta non si apre ({reason}): serve a ogni job, per i comandi e per leggere le modifiche"
    return None


def leftovers(config: Config) -> None:
    """Remove the areas of the jobs that a stop of the runner has cut."""
    try:
        sandbox.remove_tree(config.data_dir / AREAS)
    except (OSError, subprocess.SubprocessError):
        log.warning("le aree dei job interrotti non si riescono a togliere")


def trim(cache: Path) -> None:
    with contextlib.suppress(OSError, subprocess.SubprocessError, ValueError, IndexError):
        used = subprocess.run(["du", "-sm", "--", str(cache)], capture_output=True, text=True, timeout=60, check=False).stdout
        if int(used.split()[0]) > CACHE_CAP_MIB:
            sandbox.remove_tree(cache)


def disk_is_full(config: Config, floor_mib: int) -> bool:
    found = os.statvfs(config.data_dir)
    return found.f_bavail * found.f_frsize < floor_mib * 2**20 or (found.f_files > 0 and found.f_favail < 10_000)
