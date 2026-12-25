"""The commit a job starts from, and the branches work is left on: the remote's version of a branch, not the copy
nobody has pulled.

Call these functions under the repository's lock. Nothing here touches the checkout.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from . import gitops

REASON_CAP = 300
WORK_BRANCHES = ("wip/", "agent/")  # where a person or an agent leaves work for the other
BRANCHES_CAP = 50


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


async def _main_branch(repo: Path, declared: str | None, fetched: bool) -> tuple[str, Base] | None:
    """The repository's main branch and where it is: the `declared` one of the manifest, else the remote's default."""
    if declared and gitops.valid_ref(declared) and (found := await _branch(repo, declared)):
        return declared, found
    default = await gitops.default_branch(repo, ask_remote=fetched)
    if default and (found := await _branch(repo, default)):
        return default, found
    return None


async def work_branches(repo: Path, declared: str | None, fetched: bool) -> tuple[str | None, list[dict]]:
    """The main branch, and the `wip/` and `agent/` branches of `origin`, most recent first, each with how far it is
    from the main one (`ahead`, `behind`: None if there is no main branch to compare with)."""
    main = await _main_branch(repo, declared, fetched)
    branches = await gitops.remote_branches(repo, WORK_BRANCHES, BRANCHES_CAP)
    for branch in branches:
        branch["ahead"], branch["behind"] = (
            await gitops.ahead_behind(repo, main[1].sha, branch["sha"]) if main else (None, None))
    return (main[0] if main else None), branches


async def choose(repo: Path, requested: str | None, declared: str | None, fetched: bool) -> Base | None:
    """With `requested`: that branch, or else the tag or commit as it is. Without: the `declared` branch of the
    manifest, else the remote's default branch, else HEAD. None if there is nothing to start from."""
    if requested:
        if requested != "HEAD" and (found := await _branch(repo, requested)):
            return found
        sha = await gitops.resolve_commit(repo, requested)
        return await _base(repo, requested, sha) if sha else None
    if main := await _main_branch(repo, declared, fetched):
        return main[1]
    sha = await gitops.resolve_commit(repo, "HEAD")
    return await _base(repo, await gitops.current_branch(repo) or "HEAD", sha) if sha else None
