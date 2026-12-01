"""The git commands of the runner. Always argv, never a shell."""
from __future__ import annotations

import asyncio
import contextlib
import os
import re
import signal
from dataclasses import dataclass
from pathlib import Path

PATCH_CAP = 200 * 1024
AUTHOR = ("agent-runner", "agent-runner@localhost")
REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/@^~{}-]*$")


class GitError(RuntimeError):
    def __init__(self, message: str, stderr: str = "") -> None:
        super().__init__(message)
        self.stderr = stderr  # the whole of git's stderr: `message` keeps only its tail


class GitTimeout(GitError):
    pass


def _env() -> dict[str, str]:
    return {**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}


async def git(*args: str, cwd: Path, check: bool = True, timeout: float | None = None) -> str:
    """Run git. With `timeout` the command runs in its own process group, killed whole when the time is up."""
    proc = await asyncio.create_subprocess_exec(
        "git", *args, cwd=cwd, env=_env(), start_new_session=timeout is not None,
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except TimeoutError:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
        await proc.wait()
        raise GitTimeout(f"git {args[0]}: timeout dopo {timeout:g} s") from None
    if check and proc.returncode != 0:
        text = err.decode(errors="replace").strip()
        raise GitError(f"git {args[0]}: {text[-500:]}", text)
    return out.decode(errors="replace")


async def toplevel(path: Path) -> Path | None:
    """The repository root that contains `path`, or None if it is not in a git repository."""
    if not path.is_dir():
        return None
    try:
        out = await git("rev-parse", "--show-toplevel", cwd=path)
    except GitError:
        return None
    return Path(out.strip()).resolve()


def valid_ref(ref: str) -> bool:
    return bool(REF_RE.match(ref)) and ".." not in ref and len(ref) <= 200


async def resolve_commit(repo: Path, ref: str) -> str | None:
    try:
        out = await git("rev-parse", "--verify", "--quiet", "--end-of-options", f"{ref}^{{commit}}", cwd=repo)
    except GitError:
        return None
    return out.strip() or None


async def add_worktree(repo: Path, path: Path, branch: str, base_sha: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    await git("worktree", "add", "--quiet", "-b", branch, str(path), base_sha, cwd=repo)


async def remove_worktree(repo: Path, path: Path) -> None:
    if path.exists():
        await git("worktree", "remove", "--force", str(path), cwd=repo, check=False)
    await git("worktree", "prune", cwd=repo, check=False)


async def branch_exists(repo: Path, branch: str) -> bool:
    out = await git("branch", "--list", branch, cwd=repo, check=False)
    return bool(out.strip())


async def delete_branch(repo: Path, branch: str) -> None:
    await git("branch", "-D", branch, cwd=repo)


@dataclass
class Diff:
    stat: str
    patch: str
    patch_truncated: bool
    paths: list[str]

    @property
    def empty(self) -> bool:
        return not self.paths


async def staged_diff(worktree: Path, base_sha: str) -> Diff:
    """Stage everything in the worktree and diff the index against the base commit."""
    await git("add", "--all", cwd=worktree)
    stat = await git("diff", "--cached", "--no-renames", "--stat", base_sha, cwd=worktree)
    names = await git("diff", "--cached", "--no-renames", "--name-only", "-z", base_sha, cwd=worktree)
    patch = await git("diff", "--cached", "--no-renames", base_sha, cwd=worktree)
    truncated = len(patch.encode()) > PATCH_CAP
    if truncated:
        patch = patch.encode()[:PATCH_CAP].decode(errors="ignore")
    return Diff(stat=stat.rstrip(), patch=patch, patch_truncated=truncated, paths=[p for p in names.split("\0") if p])


def touches_agents_md(paths: list[str]) -> list[str]:
    return [path for path in paths if Path(path).name.lower() == "agents.md"]


async def commit_index(worktree: Path, message: str) -> str:
    """Commit what is staged on the job's branch with the runner's fixed identity."""
    name, email = AUTHOR
    await git(
        "-c", f"user.name={name}", "-c", f"user.email={email}", "-c", "commit.gpgsign=false",
        "commit", "--quiet", "--no-verify", "-m", message, cwd=worktree,
    )
    return (await git("rev-parse", "HEAD", cwd=worktree)).strip()


# ── publishing a job's branch ─────────────────────────────────────────────────

PUBLISH_TIMEOUT = 60.0
# `scheme://user:password@host` loses the credentials; for http(s) a bare `user@` (a token) goes too
URL_CREDENTIALS = re.compile(r"\b(https?://)[^/@\s]*@|\b([a-z][a-z0-9+.-]*://)[^/@\s:]*:[^/@\s]*@", re.IGNORECASE)
GITHUB_FORMS = (
    re.compile(r"^git@github\.com:([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$"),
    re.compile(r"^https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$"),
)


def strip_credentials(text: str) -> str:
    """Take `user:token@` out of every URL in `text`: a remote address, or a git error that quotes one."""
    return URL_CREDENTIALS.sub(lambda m: m.group(1) or m.group(2), text)


def compare_url(remote: str, base_sha: str | None, branch: str) -> str | None:
    """The GitHub page that compares the branch with its base, for a GitHub `origin`; None for any other remote."""
    if not base_sha:
        return None
    for form in GITHUB_FORMS:
        match = form.match(remote)
        if match:
            owner, repo = match.groups()
            return f"https://github.com/{owner}/{repo}/compare/{base_sha}...{branch}?expand=1"
    return None


async def origin_url(repo: Path) -> str | None:
    """The URL of `origin` without credentials, or None if there is no `origin`."""
    out = (await git("remote", "get-url", "origin", cwd=repo, check=False)).strip()
    return strip_credentials(out) or None


async def push_branch(repo: Path, branch: str) -> None:
    """Push `refs/heads/<branch>` to the same name on `origin`: only that ref, never forced."""
    ref = f"refs/heads/{branch}"
    await git("push", "origin", f"{ref}:{ref}", cwd=repo, timeout=PUBLISH_TIMEOUT)


async def delete_remote_branch(repo: Path, branch: str) -> None:
    await git("push", "origin", "--delete", f"refs/heads/{branch}", cwd=repo, timeout=PUBLISH_TIMEOUT)
