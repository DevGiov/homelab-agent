"""What a job has changed, as one commit on its branch. The worktree is full of things a program nobody trusts has written:
git reads it in an area (`collect`), and what comes out is checked here as if a stranger had pushed it. The runner's own git
never enters the worktree.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from . import gitops
from .sandbox import scope
from .sandbox_config import SandboxConfig

PACK_CAP = 100 * 1024 * 1024
CHANGES_CAP = 100 * 1024 * 1024  # bytes of the new files
LIST_CAP = 8 * 1024 * 1024  # the names of the changed files: tens of thousands
PATCH_CAP = 200 * 1024
STAT_CAP = 64 * 1024
COLLECT_SECONDS = 180.0
CHECK_SECONDS = 120.0
AUTHOR = ("agent-runner", "agent-runner@localhost")
GITLINK = "160000"
TOO_BIG = "le modifiche pesano troppo (più di {cap} MB): forse dei file scaricati o generati non sono in .gitignore"
# Big files are never loaded whole, and are binary for a diff
CAREFUL = ("-c", "core.bigFileThreshold=8m", "-c", "pack.threads=1", "-c", "core.fsmonitor=false")
CHECK_CAPS = SandboxConfig(memory_mib=768, max_processes=64)


class Unreadable(Exception):
    """The changes cannot be taken: the reason, for the user."""


@dataclass
class Harvest:
    commit: str | None = None
    paths: list[str] = field(default_factory=list)
    stat: str = ""
    patch: str = ""
    patch_truncated: bool = False
    refused: str | None = None  # why the changes were not taken
    notes: list[str] = field(default_factory=list)


def request(worktree: Path, repository: Path, admin: Path, scratch: str, base_sha: str, message: str) -> str:
    """The argument of collect.py."""
    name, email = AUTHOR
    return json.dumps({"worktree": str(worktree), "repository": str(repository), "admin": str(admin), "scratch": scratch,
                       "base": base_sha, "message": message, "name": name, "email": email})


async def receive(proc: asyncio.subprocess.Process, pack: Path) -> dict:
    """What collect.py says, with the pack written to `pack`."""
    assert proc.stdout
    try:
        said = json.loads(await proc.stdout.readline())
        commit, lists = said["commit"], (said["removed"], said["skipped"])
        fine = (commit is None or re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", commit)) and all(
            isinstance(items, list) and all(isinstance(item, str) for item in items) for items in lists)
    except (ValueError, KeyError, TypeError, RecursionError):
        fine = False
    if not fine:
        raise Unreadable("git non è riuscito a leggere le modifiche")
    size = 0
    with pack.open("wb") as target:
        while chunk := await proc.stdout.read(1 << 20):
            size += len(chunk)
            if size > PACK_CAP:
                raise Unreadable(TOO_BIG.format(cap=PACK_CAP // 2**20))
            target.write(chunk)
    return said


async def accept(repo: Path, objects: Path, pack: Path, incoming: Path, commit: str, base_sha: str, branch: str) -> Harvest:
    """Check the pack in quarantine; take it in the repository, and move the branch, only if everything is as expected."""
    incoming.mkdir()
    aside = {"GIT_OBJECT_DIRECTORY": str(incoming), "GIT_ALTERNATE_OBJECT_DIRECTORIES": str(objects)}
    try:
        await _index(repo, pack, aside)
        parents = (await _git(repo, "rev-list", "--parents", "--max-count=1", commit, env=aside)).split()[1:]
        entries = await _changes(repo, base_sha, commit, aside)
        size = await _size(repo, [sha for *_, sha, _ in entries if sha.strip("0")], aside)
    except gitops.GitError as err:
        raise Unreadable(f"le modifiche non sono valide per git ({str(err)[-200:]})") from None
    found = Harvest(paths=[path for *_, path in entries])
    if parents != [base_sha]:
        raise Unreadable("il commit non parte dal punto giusto")
    if touched := [path for path in found.paths if Path(path).name.casefold() == "agents.md"]:
        found.refused = "il diff modifica AGENTS.md: " + ", ".join(touched)
    elif links := [path for old, new, _, path in entries if GITLINK in (old, new)]:
        found.refused = "il diff tocca un sottomodulo o un repository annidato: " + ", ".join(links[:5])
    elif size > CHANGES_CAP:
        found.refused = TOO_BIG.format(cap=CHANGES_CAP // 2**20)
    if found.refused:
        return found
    await _index(repo, pack, {})
    await _git(repo, "update-ref", f"refs/heads/{branch}", commit, base_sha)
    found.commit = commit
    diff = ("diff-tree", "-r", "--no-commit-id", "--no-renames", "--no-ext-diff", "--no-textconv")
    stat, _ = await _capped(repo, STAT_CAP, *diff, "--stat", base_sha, commit)
    patch, found.patch_truncated = await _capped(repo, PATCH_CAP, *diff, "-p", base_sha, commit)
    found.stat, found.patch = stat.decode(errors="replace").rstrip(), patch.decode(errors="ignore")
    return found


async def _git(repo: Path, *args: str, env: dict[str, str] | None = None) -> str:
    return await gitops.git(*CAREFUL, *args, cwd=repo, timeout=CHECK_SECONDS, env=env)


async def _index(repo: Path, pack: Path, env: dict[str, str]) -> None:
    """Read the pack into the object folder of `env`, or of the repository. In a scope: a small pack can hold huge files."""
    with pack.open("rb") as source:
        proc = await asyncio.create_subprocess_exec(
            *scope(CHECK_CAPS, None), "git", *CAREFUL, "index-pack", "--strict", "--stdin", cwd=repo, start_new_session=True,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C", **env}, stdin=source,
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
        try:
            _, err = await asyncio.wait_for(proc.communicate(), CHECK_SECONDS)
        except BaseException as why:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, 9)
            await proc.wait()
            if isinstance(why, TimeoutError):
                raise gitops.GitTimeout(f"index-pack: timeout dopo {CHECK_SECONDS:g} s") from None
            raise
    if proc.returncode != 0:
        raise gitops.GitError("index-pack: " + (err.decode(errors="replace").strip() or f"uscita {proc.returncode}"))


async def _capped(repo: Path, cap: int, *args: str, env: dict[str, str] | None = None) -> tuple[bytes, bool]:
    """The first `cap` bytes of what git prints, and whether there was more."""
    proc = await asyncio.create_subprocess_exec(
        "git", *CAREFUL, *args, cwd=repo, env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C", **(env or {})},
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    assert proc.stdout
    kept = bytearray()
    try:
        async with asyncio.timeout(CHECK_SECONDS):
            while len(kept) <= cap and (chunk := await proc.stdout.read(65536)):
                kept += chunk
            if len(kept) <= cap and await proc.wait() != 0:
                raise gitops.GitError(f"git {args[0]}: uscita {proc.returncode}")
    except TimeoutError:
        raise gitops.GitTimeout(f"git {args[0]}: timeout dopo {CHECK_SECONDS:g} s") from None
    finally:
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        await proc.wait()
    return bytes(kept[:cap]), len(kept) > cap


async def _changes(repo: Path, base_sha: str, commit: str, env: dict[str, str]) -> list[tuple[str, str, str, str]]:
    """The changed files: old mode, new mode, new object, path."""
    raw, more = await _capped(repo, LIST_CAP, "diff-tree", "-r", "-z", "--raw", "--no-abbrev", "--no-renames", "--no-commit-id",
                              base_sha, commit, env=env)
    if more:
        raise Unreadable("le modifiche toccano troppi file: forse dei file scaricati o generati non sono in .gitignore")
    parts = raw.split(b"\0")
    entries = []
    for about, path in zip(parts[::2], parts[1::2], strict=False):
        old, new, _, sha, _ = about.decode().removeprefix(":").split(" ")
        entries.append((old, new, sha, path.decode(errors="replace")))
    return entries


async def _size(repo: Path, shas: list[str], env: dict[str, str]) -> int:
    proc = await asyncio.create_subprocess_exec(
        "git", "cat-file", "--batch-check=%(objectsize)", cwd=repo, env={**os.environ, "LC_ALL": "C", **env},
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    out, _ = await asyncio.wait_for(proc.communicate("".join(f"{sha}\n" for sha in shas).encode()), CHECK_SECONDS)
    return sum(int(line) for line in out.split() if line.isdigit())


def discard(folder: Path) -> None:
    shutil.rmtree(folder, ignore_errors=True)
