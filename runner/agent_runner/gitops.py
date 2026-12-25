"""The git commands of the runner. Always argv, never a shell."""
from __future__ import annotations

import asyncio
import contextlib
import os
import re
import signal
from dataclasses import dataclass
from pathlib import Path

from .sandbox import git_env, remove_tree

PATCH_CAP = 200 * 1024
CHANGES_CAP = 100 * 1024 * 1024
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


# For the commands that reach the remote unattended: no askpass window, no interactive credential helper. ssh has no
# terminal to ask on, because a command with a timeout runs in a session of its own.
NO_PROMPT = {"GIT_ASKPASS": "", "SSH_ASKPASS": "", "SSH_ASKPASS_REQUIRE": "never", "GCM_INTERACTIVE": "never"}


async def git(*args: str, cwd: Path, check: bool = True, timeout: float | None = None,
              env: dict[str, str] | None = None) -> str:
    """Run git. With `timeout` the command runs in its own process group, killed whole when the time is up."""
    proc = await asyncio.create_subprocess_exec(
        "git", *args, cwd=cwd, env={**_env(), **(env or {})}, start_new_session=timeout is not None,
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except TimeoutError:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
        await proc.wait()
        raise GitTimeout(f"git {args[0]}: timeout dopo {timeout:g} s") from None
    except asyncio.CancelledError:  # the runner is stopping
        if timeout is not None:  # a git waiting on the network must not outlive it
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
        await proc.communicate()  # a local git (a worktree being written) is left to finish
        raise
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


# ── the remote, before a job ──────────────────────────────────────────────────

FETCH_TIMEOUT = 60.0


async def fetch(repo: Path) -> None:
    """Refresh the remote-tracking branches of `origin`. It never touches the checkout, the local branches or the tags."""
    await git("-c", "fetch.pruneTags=false", "-c", "remote.origin.pruneTags=false", "fetch", "--quiet", "--prune",
              "--no-recurse-submodules", "origin", cwd=repo, timeout=FETCH_TIMEOUT, env=NO_PROMPT)


async def default_branch(repo: Path, ask_remote: bool) -> str | None:
    """The default branch of `origin`: what the remote says now if it answers, else what the clone recorded."""
    if ask_remote:
        try:
            out = await git("ls-remote", "--symref", "origin", "HEAD", cwd=repo, timeout=FETCH_TIMEOUT, env=NO_PROMPT)
        except GitError:
            out = ""
        for line in out.splitlines():
            if line.startswith("ref: refs/heads/"):
                return line.removeprefix("ref: refs/heads/").split("\t")[0]
    out = (await git("symbolic-ref", "--quiet", "refs/remotes/origin/HEAD", cwd=repo, check=False)).strip()
    return out.removeprefix("refs/remotes/origin/") or None


async def remote_branches(repo: Path, prefixes: tuple[str, ...], limit: int) -> list[dict]:
    """The branches of `origin` under `prefixes`, as last fetched: `name`, `sha`, `date`, `subject`, newest first."""
    out = await git(
        "for-each-ref", "--sort=-committerdate", f"--count={limit}",
        "--format=%(refname:lstrip=3)%00%(objectname)%00%(committerdate:iso-strict)%00%(contents:subject)",
        *(f"refs/remotes/origin/{prefix}" for prefix in prefixes), cwd=repo,
    )
    keys = ("name", "sha", "date", "subject")
    return [dict(zip(keys, line.split("\0"), strict=True)) for line in out.split("\n") if line]


async def ahead_behind(repo: Path, base_sha: str, sha: str) -> tuple[int, int]:
    """The commits of `sha` that are not in `base_sha`, and those of `base_sha` that are not in `sha`."""
    behind, ahead = (await git("rev-list", "--left-right", "--count", f"{base_sha}...{sha}", cwd=repo)).split()
    return int(ahead), int(behind)


async def current_branch(repo: Path) -> str | None:
    """The branch the checkout is on; None with a detached HEAD."""
    return (await git("symbolic-ref", "--quiet", "--short", "HEAD", cwd=repo, check=False)).strip() or None


async def commit_date(repo: Path, sha: str) -> str:
    """The committer date of a commit, ISO 8601 with its offset."""
    return (await git("show", "-s", "--format=%cI", sha, cwd=repo)).strip()


async def count_commits(repo: Path, base_sha: str, ref: str) -> int:
    """The commits of `ref` that are not in `base_sha`."""
    return int((await git("rev-list", "--count", f"{base_sha}..{ref}", cwd=repo)).strip())


async def add_worktree(repo: Path, path: Path, branch: str, base_sha: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    await git("worktree", "add", "--quiet", "-b", branch, str(path), base_sha, cwd=repo)


async def remove_worktree(repo: Path, path: Path) -> None:
    if path.exists():
        await git("worktree", "remove", "--force", str(path), cwd=repo, check=False)
        await asyncio.to_thread(remove_tree, path)  # what git could not remove: a job may have closed its folders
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
    size: int = 0  # bytes of the changed files; over CHANGES_CAP there is no patch

    @property
    def empty(self) -> bool:
        return not self.paths


async def staged_diff(worktree: Path, git_dir: Path, base_sha: str) -> Diff:
    """Stage everything in the worktree and diff the index against the base commit. A job has written there: call
    `sandbox.clean` first."""
    env = git_env(worktree, git_dir)
    await git("add", "--all", cwd=worktree, env=env)
    against = ("diff", "--cached", "--no-renames", "--no-ext-diff", "--no-textconv")
    names = await git(*against, "--name-only", "-z", base_sha, cwd=worktree, env=env)
    paths = [path for path in names.split("\0") if path]
    size = sum((worktree / path).lstat().st_size for path in paths if os.path.lexists(worktree / path))
    if size > CHANGES_CAP:
        return Diff(stat="", patch="", patch_truncated=True, paths=paths, size=size)
    stat = await git(*against, "--stat", base_sha, cwd=worktree, env=env)
    patch = await git(*against, base_sha, cwd=worktree, env=env)
    truncated = len(patch.encode()) > PATCH_CAP
    if truncated:
        patch = patch.encode()[:PATCH_CAP].decode(errors="ignore")
    return Diff(stat=stat.rstrip(), patch=patch, patch_truncated=truncated, paths=paths, size=size)


def touches_agents_md(paths: list[str]) -> list[str]:
    return [path for path in paths if Path(path).name.lower() == "agents.md"]


async def commit_index(worktree: Path, git_dir: Path, message: str) -> str:
    """Commit what is staged on the job's branch with the runner's fixed identity."""
    env = git_env(worktree, git_dir)
    name, email = AUTHOR
    await git(
        "-c", f"user.name={name}", "-c", f"user.email={email}", "-c", "commit.gpgsign=false",
        "commit", "--quiet", "--no-verify", "-m", message, cwd=worktree, env=env,
    )
    return (await git("rev-parse", "HEAD", cwd=worktree, env=env)).strip()


# ── publishing a job's branch ─────────────────────────────────────────────────

PUBLISH_TIMEOUT = 60.0
# `scheme://user:password@host` loses the credentials; for http(s) a bare `user@` (a token) goes too
URL_CREDENTIALS = re.compile(r"\b(https?://)[^/\s]*@|\b([a-z][a-z0-9+.-]*://)[^/@\s:]*:[^/\s]*@", re.IGNORECASE)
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
