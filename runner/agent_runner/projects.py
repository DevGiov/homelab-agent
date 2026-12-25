"""The projects repository: one folder of text files per project, written only through this module.

Every operation takes the runner's lock for the repository (the same one the jobs use), writes one file at a time (or
removes one project's folder), commits only that, and pushes only `projects_repo` to `origin <projects_branch>`. There is no way here to push
anywhere else, to force, to reset or to check out another branch (T4A_CONTRACT 1.2-1.4).
"""
from __future__ import annotations

import contextlib
import hashlib
import logging
import os
import re
import shutil
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from . import gitops
from .config import Config
from .gitops import GitError
from .runner import Runner

log = logging.getLogger(__name__)

SLUG_RE = re.compile(r"[a-z0-9][a-z0-9-]{1,62}")
SEGMENT_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,99}")
EXTENSIONS = (".md", ".txt", ".json", ".yaml", ".yml", ".toml", ".csv")
MAX_SEGMENTS = 6
PULL_TIMEOUT = 20.0
# A read is of what was on the remote at most so long ago: another machine writes there too
READ_FRESHNESS = 30.0
READ_PULL_TIMEOUT = 8.0
PUSH_TIMEOUT = 30.0
MAX_MESSAGE = 200


class ProjectError(Exception):
    """An error with an HTTP status and a code; `extra` goes into the `detail` next to code and message."""

    def __init__(self, status: int, code: str, message: str, **extra: object) -> None:
        super().__init__(message)
        self.status, self.code, self.message, self.extra = status, code, message, extra

    def detail(self) -> dict:
        return {"code": self.code, "message": self.message, **self.extra}


def etag_of(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def check_slug(slug: str) -> str:
    if not SLUG_RE.fullmatch(slug):
        raise ProjectError(422, "bad_slug", "slug: minuscole, cifre e trattini, da 2 a 63 caratteri, inizia con lettera o cifra")
    return slug


def has_project(repo: Path, slug: str) -> bool:
    """Whether `slug` names a project folder in `repo`. A symlink in its place is not a project."""
    folder = repo / slug
    return bool(SLUG_RE.fullmatch(slug)) and not folder.is_symlink() and folder.is_dir()


def split_path(path: str) -> list[str]:
    """The segments of a file path inside a project, or `bad_path`. Pure: looks only at the name."""
    segments = path.split("/")
    if not 1 <= len(segments) <= MAX_SEGMENTS:
        raise ProjectError(422, "bad_path", f"il percorso ha da 1 a {MAX_SEGMENTS} segmenti")
    for segment in segments:
        if not SEGMENT_RE.fullmatch(segment):
            raise ProjectError(422, "bad_path", f"segmento non ammesso: {segment!r}")
    if any(segment.lower() == "agents.md" for segment in segments):
        raise ProjectError(422, "bad_path", "AGENTS.md non si scrive da qui")
    if not segments[-1].endswith(EXTENSIONS):
        raise ProjectError(422, "bad_path", f"estensioni ammesse: {' '.join(EXTENSIONS)}")
    return segments


def check_text(data: bytes, limit_kib: int) -> str:
    """The text of a file's bytes, or `bad_content` / `too_large`."""
    if b"\0" in data:
        raise ProjectError(422, "bad_content", "il contenuto contiene byte NUL")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise ProjectError(422, "bad_content", "il contenuto non è UTF-8") from None
    if len(data) > limit_kib * 1024:
        raise ProjectError(413, "too_large", f"il file supera {limit_kib} KiB")
    return text


def encode_content(content: str, limit_kib: int) -> bytes:
    try:
        data = content.encode("utf-8")
    except UnicodeEncodeError:
        raise ProjectError(422, "bad_content", "il contenuto non è UTF-8") from None
    check_text(data, limit_kib)
    return data


@dataclass
class Written:
    path: str
    etag: str
    commit: str | None
    created: bool
    pushed: bool
    push_error: str | None


class Projects:
    def __init__(self, config: Config, runner: Runner) -> None:
        assert config.projects_repo is not None
        self.config = config
        self.runner = runner
        self.repo: Path = config.projects_repo
        self.branch = config.projects_branch
        self.limit_kib = config.projects_max_file_kib

    # -- paths ---------------------------------------------------------------------------------------------------

    def project_dir(self, slug: str) -> Path:
        """The folder of a project that exists. A symlink in its place is not a project."""
        check_slug(slug)
        if not has_project(self.repo, slug):
            raise ProjectError(404, "project_not_found", "progetto inesistente")
        return self.repo / slug

    def file_path(self, slug: str, path: str) -> Path:
        """The file's place on disk. No existing component may be a symlink, and the result stays in the project."""
        segments = split_path(path)
        folder = self.project_dir(slug)
        current = folder
        for segment in segments:
            current = current / segment
            if current.is_symlink():
                raise ProjectError(422, "bad_path", "il percorso passa da un link simbolico")
            if not current.exists():
                break
            if current != folder / path and not current.is_dir():
                raise ProjectError(422, "bad_path", "un componente del percorso è un file")
        target = folder / path
        if folder.resolve() not in target.resolve().parents:
            raise ProjectError(422, "bad_path", "il percorso esce dalla cartella del progetto")
        return target

    # -- git -----------------------------------------------------------------------------------------------------

    async def refresh(self, fresh: bool) -> None:
        """Under the lock, before a read: from the remote if the copy is old, or if the caller wants it `fresh`. A read
        works also when that is not possible."""
        if not fresh and time.monotonic() - self.runner.projects_pulled_at < READ_FRESHNESS:
            return
        try:
            await self.prepare(PULL_TIMEOUT if fresh else READ_PULL_TIMEOUT)
        except ProjectError as err:
            log.warning("projects: si legge la copia com'è: %s", err)

    async def prepare(self, timeout: float = PULL_TIMEOUT) -> None:
        """Under the lock, before a write: the checkout is on the branch, then fast-forward from the remote."""
        self.runner.projects_pulled_at = time.monotonic()
        head = (await gitops.git("rev-parse", "--abbrev-ref", "HEAD", cwd=self.repo)).strip()
        if head != self.branch:
            raise ProjectError(409, "projects_wrong_branch", f"il checkout dei progetti è su {head}, non su {self.branch}")
        try:
            await gitops.git("pull", "--ff-only", "origin", self.branch, cwd=self.repo, timeout=timeout)
        except GitError as err:
            text = str(err).lower()
            if "fast-forward" in text or "diverg" in text:
                raise ProjectError(409, "projects_diverged", "il ramo dei progetti è divergente dal remoto: serve una persona") from err
            log.warning("projects: pull non riuscito, si va avanti: %s", err)

    async def push_projects(self) -> tuple[bool, str | None]:
        """Push the projects repository's branch to its origin. The only push in the runner."""
        if not self.config.projects_push:
            return False, None
        try:
            await gitops.git("push", "origin", self.branch, cwd=self.repo, timeout=PUSH_TIMEOUT)
        except GitError as err:
            log.warning("projects: push non riuscito: %s", err)
            return False, str(err)
        return True, None

    async def commit(self, message: str, paths: list[str], stage: tuple[str, ...] = ("add",)) -> str:
        """Stage `paths` with the git command `stage`, and commit them alone."""
        try:
            await gitops.git(*stage, "--", *paths, cwd=self.repo)
            # La stessa identità fissa dei commit dei job: la macchina può non avere un'identità git configurata
            name, email = gitops.AUTHOR
            await gitops.git(
                "-c", f"user.name={name}", "-c", f"user.email={email}", "-c", "commit.gpgsign=false",
                "commit", "--quiet", "--no-verify", "-m", message, "--", *paths, cwd=self.repo,
            )
            return (await gitops.git("rev-parse", "HEAD", cwd=self.repo)).strip()
        except GitError as err:
            raise ProjectError(500, "commit_failed", str(err)) from err

    # -- reads ---------------------------------------------------------------------------------------------------

    def read_bytes(self, target: Path) -> bytes | None:
        """The bytes of a regular file (never through a symlink), or None."""
        if target.is_symlink() or not target.is_file():
            return None
        return target.read_bytes()

    def walk(self, folder: Path) -> list[tuple[str, bytes]]:
        """Every file of a project that follows the naming and content rules, sorted by path."""
        found: list[tuple[str, bytes]] = []

        def visit(directory: Path, prefix: str, depth: int) -> None:
            with os.scandir(directory) as entries:
                for entry in sorted(entries, key=lambda e: e.name):
                    if entry.is_symlink() or not SEGMENT_RE.fullmatch(entry.name):
                        continue
                    relative = prefix + entry.name
                    if entry.is_dir(follow_symlinks=False):
                        if depth < MAX_SEGMENTS:
                            visit(Path(entry.path), relative + "/", depth + 1)
                        continue
                    if not entry.is_file(follow_symlinks=False):
                        continue
                    try:
                        split_path(relative)
                        data = Path(entry.path).read_bytes()
                        check_text(data, self.limit_kib)
                    except ProjectError:
                        continue
                    found.append((relative, data))

        visit(folder, "", 1)
        return sorted(found)

    async def list_projects(self) -> dict:
        async with self.runner.lock(self.repo):
            await self.refresh(False)
            projects = []
            with os.scandir(self.repo) as scan:
                entries = sorted(scan, key=lambda e: e.name)
            for entry in entries:
                if not SLUG_RE.fullmatch(entry.name) or entry.is_symlink() or not entry.is_dir(follow_symlinks=False):
                    continue
                folder = Path(entry.path)
                files = self.walk(folder)
                updated = await self.updated_at(entry.name, folder)
                title = entry.name
                readme = dict(files).get("README.md")
                if readme is not None:
                    for line in readme.decode("utf-8").splitlines():
                        if line.startswith("# "):
                            title = line[2:].strip() or entry.name
                            break
                projects.append({"slug": entry.name, "title": title, "updated_at": updated, "files": len(files)})
        projects.sort(key=lambda p: p["updated_at"], reverse=True)
        return {"repo": str(self.repo.relative_to(self.config.workspace_root)), "projects": projects}

    async def updated_at(self, slug: str, folder: Path) -> str:
        out = (await gitops.git("log", "-1", "--format=%ct", "--", slug, cwd=self.repo, check=False)).strip()
        stamp = float(out) if out.isdigit() else folder.stat().st_mtime
        return datetime.fromtimestamp(stamp, UTC).isoformat()

    async def list_files(self, slug: str) -> dict:
        async with self.runner.lock(self.repo):
            await self.refresh(False)
            folder = self.project_dir(slug)
            files = [{"path": path, "size": len(data), "etag": etag_of(data)} for path, data in self.walk(folder)]
        return {"slug": slug, "files": files}

    async def read_file(self, slug: str, path: str, fresh: bool = False) -> dict:
        async with self.runner.lock(self.repo):
            await self.refresh(fresh)
            target = self.file_path(slug, path)
            data = self.read_bytes(target)
            if data is None:
                raise ProjectError(404, "file_not_found", "file inesistente")
            text = check_text(data, self.limit_kib)
        return {"path": path, "content": text, "size": len(data), "etag": etag_of(data)}

    # -- writes --------------------------------------------------------------------------------------------------

    async def create(self, slug: str, title: str, goal: str) -> dict:
        check_slug(slug)
        if "\0" in title or "\n" in title or "\r" in title:
            raise ProjectError(422, "bad_content", "il titolo è una riga di testo")
        files = {
            "README.md": encode_content(f"# {title}\n\n{goal}\n", self.limit_kib),
            "brief.md": b"# Brief\n",
            "plan.md": b"# Piano\n",
        }
        async with self.runner.lock(self.repo):
            await self.prepare()
            folder = self.repo / slug
            if os.path.lexists(folder):
                raise ProjectError(409, "project_exists", "esiste già un progetto con questo slug")
            folder.mkdir()
            try:
                for name, data in files.items():
                    (folder / name).write_bytes(data)
                commit = await self.commit(f"project {slug}: create", [f"{slug}/{name}" for name in files])
            except BaseException:
                await self.rollback_create(slug, folder, list(files))
                raise
            pushed, push_error = await self.push_projects()
        return {"slug": slug, "commit": commit, "pushed": pushed, "push_error": push_error}

    async def rollback_create(self, slug: str, folder: Path, names: list[str]) -> None:
        for name in names:
            with contextlib.suppress(OSError):
                (folder / name).unlink()
            await gitops.git("rm", "--cached", "--ignore-unmatch", "-q", "--", f"{slug}/{name}", cwd=self.repo, check=False)
        with contextlib.suppress(OSError):
            folder.rmdir()

    async def write_file(self, slug: str, path: str, content: str, message: str | None, etag: str | None, check_etag: bool) -> Written:
        data = encode_content(content, self.limit_kib)
        if message is not None and ("\0" in message or len(message) > MAX_MESSAGE):
            raise ProjectError(422, "bad_content", "il messaggio è testo, al massimo 200 caratteri")
        async with self.runner.lock(self.repo):
            target = self.file_path(slug, path)  # also: the project exists
            await self.prepare()
            target = self.file_path(slug, path)  # the pull may have changed the tree
            current = self.read_bytes(target)
            if target.is_dir():
                raise ProjectError(422, "bad_path", "il percorso è una cartella")
            current_etag = etag_of(current) if current is not None else None
            if check_etag and etag != current_etag:
                raise ProjectError(409, "conflict", "il file è cambiato", etag=current_etag)
            new_etag = etag_of(data)
            if current is not None and new_etag == current_etag:
                return Written(path, new_etag, None, False, False, None)
            created = current is None
            relative = f"{slug}/{path}"
            self.write_atomic(target, data)
            try:
                commit = await self.commit(f"project {slug}: {(message or '').strip() or f'update {path}'}", [relative])
            except BaseException:
                await self.rollback_write(target, relative, current)
                raise
            pushed, push_error = await self.push_projects()
        return Written(path, new_etag, commit, created, pushed, push_error)

    async def delete(self, slug: str) -> dict:
        """Remove a project's folder with one commit: git's history keeps its files. A file git does not hold as it is
        would be lost for good, so a folder with one is left alone."""
        async with self.runner.lock(self.repo):
            self.project_dir(slug)
            await self.prepare()
            folder = self.project_dir(slug)  # the pull may have changed the tree
            if await gitops.git("status", "--porcelain", "--untracked-files=all", "--ignored", "--", slug, cwd=self.repo):
                raise ProjectError(409, "project_uncommitted",
                                   "il progetto ha file non committati, che andrebbero persi: serve una persona")
            commit, pushed, push_error = None, False, None
            if await gitops.git("ls-files", "--", slug, cwd=self.repo):  # empty folders alone have nothing to commit
                try:
                    commit = await self.commit(f"project {slug}: delete", [slug], stage=("rm", "-r", "-q"))
                except BaseException:
                    await gitops.git("checkout", "-q", "HEAD", "--", slug, cwd=self.repo, check=False)
                    raise
                pushed, push_error = await self.push_projects()
            if folder.is_dir():  # what git does not see: empty folders. rmtree never follows a symlink
                shutil.rmtree(folder)
        return {"slug": slug, "commit": commit, "pushed": pushed, "push_error": push_error}

    def write_atomic(self, target: Path, data: bytes) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        temp = target.parent / f".{target.name}.{uuid.uuid4().hex[:8]}.tmp"
        try:
            temp.write_bytes(data)
            os.replace(temp, target)
        finally:
            with contextlib.suppress(OSError):
                temp.unlink()

    async def rollback_write(self, target: Path, relative: str, previous: bytes | None) -> None:
        if previous is None:
            with contextlib.suppress(OSError):
                target.unlink()
            await gitops.git("rm", "--cached", "--ignore-unmatch", "-q", "--", relative, cwd=self.repo, check=False)
        else:
            self.write_atomic(target, previous)
            await gitops.git("add", "--", relative, cwd=self.repo, check=False)
