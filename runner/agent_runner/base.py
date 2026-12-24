"""The commit a job starts from: the remote's version of a branch, not the copy nobody has pulled.

Call both functions under the repository's lock. Nothing here touches the checkout.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from . import gitops

REASON_CAP = 300


@dataclass
class Base:
    ref: str  # what was used: "origin/dev", a local branch, a tag, a commit id
    sha: str
    date: str
    left_out: int = 0  # commits of the local branch that the remote does not have


async def update(repo: Path) -> str | None:
    """Fetch `origin`. None if it worked, else why not, without credentials: the job goes on with what is there."""
    try:
        await gitops.fetch(repo)
    except gitops.GitError as err:
        text = " ".join((err.stderr or str(err)).split())
        return gitops.strip_credentials(text)[:REASON_CAP] or "git fetch non riuscito"
    return None


async def _base(repo: Path, ref: str, sha: str, left_out: int = 0) -> Base:
    return Base(ref, sha, await gitops.commit_date(repo, sha), left_out)


async def _branch(repo: Path, name: str) -> Base | None:
    """The branch `name`: the remote's version if there is one, else the local one; None if it is neither."""
    local = f"refs/heads/{name}"
    local_sha = await gitops.resolve_commit(repo, local)
    remote_sha = await gitops.resolve_commit(repo, f"refs/remotes/origin/{name}")
    if remote_sha is None:
        return await _base(repo, name, local_sha) if local_sha else None
    left_out = await gitops.count_commits(repo, remote_sha, local) if local_sha else 0
    return await _base(repo, f"origin/{name}", remote_sha, left_out)


async def known(repo: Path, ref: str) -> bool:
    """Whether a requested `ref` is something a job can start from."""
    if await gitops.resolve_commit(repo, ref):
        return True
    return await gitops.resolve_commit(repo, f"refs/remotes/origin/{ref}") is not None


async def choose(repo: Path, requested: str | None, declared: str | None, fetched: bool) -> Base | None:
    """With `requested`: that branch, or else the tag or commit as it is. Without: the `declared` branch of the
    manifest, else the remote's default branch, else HEAD. None if there is nothing to start from."""
    if requested:
        if requested != "HEAD" and (found := await _branch(repo, requested)):
            return found
        sha = await gitops.resolve_commit(repo, requested)
        return await _base(repo, requested, sha) if sha else None
    if declared and gitops.valid_ref(declared) and (found := await _branch(repo, declared)):
        return found
    default = await gitops.default_branch(repo, ask_remote=fetched)
    if default and (found := await _branch(repo, default)):
        return found
    sha = await gitops.resolve_commit(repo, "HEAD")
    return await _base(repo, await gitops.current_branch(repo) or "HEAD", sha) if sha else None
