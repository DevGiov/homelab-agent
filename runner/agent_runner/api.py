"""HTTP API of the runner. Every route but /health needs the shared token in `X-Runner-Token`."""
from __future__ import annotations

import asyncio
import hmac
import json
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from . import __version__, base, gitops, models
from .config import Config
from .projects import ProjectError, Projects, has_project
from .repos import ManifestError, list_repos
from .runner import Runner
from .store import STATUSES, TERMINAL, Store, now, today
from .workplace import Workplace

KEEPALIVE_SECONDS = 15


class Limits(BaseModel):
    model_config = ConfigDict(extra="forbid")
    minutes: int | None = Field(default=None, ge=1)


class JobRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cli: str
    repo: str = Field(min_length=1, max_length=1000)
    brief: str = Field(min_length=1, max_length=200_000)
    base_ref: str | None = None
    test_command: list[str] | None = None
    limits: Limits | None = None
    project: str | None = None  # the slug of a project: the protected area shows its folder, read only
    offline: bool = False  # in the protected area, no network but the model
    model: str | None = Field(default=None, min_length=1, max_length=200)  # of a CLI with `local`


class ProjectCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    slug: str = Field(max_length=200)
    title: str = Field(min_length=1, max_length=200)
    goal: str = Field(default="", max_length=20_000)


class FilePut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: str
    message: str | None = None
    etag: str | None = None  # null means "the file must not exist"; absent means "no check"


class NoteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=20_000)


def error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message})


def summary(job: dict) -> dict:
    keys = (
        "id", "cli", "repo", "status", "reason", "minutes", "base_ref", "base_sha", "branch", "branch_deleted",
        "test_command", "session_id", "created_at", "started_at", "finished_at", "published_at",
        "base_used", "base_date", "fetched", "fetch_error", "left_out", "project", "offline", "model",
    )
    out = {key: job[key] for key in keys}
    out["job_id"] = out.pop("id")
    return out


async def delete_remote(repo: Path, branch: str) -> tuple[bool, str | None]:
    """Delete `branch` on `origin`: (deleted, error). A branch that is already gone there counts as deleted."""
    try:
        await gitops.delete_remote_branch(repo, branch)
    except gitops.GitError as err:
        if "remote ref does not exist" in err.stderr:
            return True, None
        return False, gitops.strip_credentials(str(err))
    return True, None


def sse(kind: str, data: dict, event_id: int | None = None) -> str:
    head = f"id: {event_id}\n" if event_id is not None else ""
    return f"{head}event: {kind}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def create_app(config: Config, workplace: type[Workplace] = Workplace) -> FastAPI:
    token = config.read_token().encode()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        config.runs_dir.mkdir(parents=True, exist_ok=True)
        store = Store(config.db_path)
        runner = Runner(config, store, workplace=workplace)
        app.state.store, app.state.runner = store, runner
        await runner.start()
        try:
            yield
        finally:
            await runner.shutdown()
            store.close()

    app = FastAPI(title="agent-runner", version=__version__, lifespan=lifespan)

    @app.exception_handler(ProjectError)
    async def project_error(_: Request, err: ProjectError) -> JSONResponse:
        return JSONResponse({"detail": err.detail()}, status_code=err.status)

    def check_token(x_runner_token: Annotated[str | None, Header()] = None) -> None:
        if x_runner_token is None or not hmac.compare_digest(x_runner_token.encode(), token):
            raise error(401, "unauthorized", "token mancante o errato")

    auth = [Depends(check_token)]

    def get_job(request: Request, job_id: str) -> dict:
        job = request.app.state.store.get(job_id)
        if job is None:
            raise error(404, "not_found", "job inesistente")
        return job

    async def validate_repo(raw: str) -> Path:
        if Path(raw).is_absolute():
            raise error(422, "repo_outside_root", "repo è un percorso relativo a workspace_root")
        root = config.workspace_root
        path = (root / raw).resolve()
        if root not in path.parents:
            raise error(422, "repo_outside_root", "repo deve stare dentro workspace_root")
        if await gitops.toplevel(path) != path:
            raise error(422, "repo_not_git", "repo non è la radice di un repository git")
        work = (root / "work").resolve()
        if (path == work or work in path.parents) and path not in config.allow_work:
            raise error(403, "work_not_allowed", "i repository sotto work/ servono un'autorizzazione (allow_work)")
        return path

    @app.get("/health")
    async def health() -> dict:
        return {"ok": True, "version": __version__}

    @app.get("/info", dependencies=auth)
    async def info(request: Request) -> dict:
        store: Store = request.app.state.store
        day = today()
        return {
            "clis": [{"id": spec.id, "name": spec.name, "commands": spec.sandbox, "resume": spec.resume,
                      "local": spec.local, "available": spec.available} for spec in config.clis.values()],
            "limits": {"max_parallel_total": config.max_parallel_total,
                       "max_parallel_per_cli": config.max_parallel_per_cli,
                       "max_jobs_per_day_per_cli": config.max_jobs_per_day_per_cli,
                       "max_minutes_per_job": config.max_minutes_per_job},
            "jobs_today": {cli: store.count_day(cli, day) for cli in config.clis},
            "projects_repo": str(config.projects_repo.relative_to(config.workspace_root)) if config.projects_repo else None,
        }

    @app.get("/models", dependencies=auth)
    async def local_models() -> dict:
        """The models a CLI with `local` can use."""
        if config.model is None:
            return {"models": [], "default": None, "in_use": None}
        server = await models.ask(config.model)
        if server.listed is None:
            raise error(503, "models_unavailable", "il server dei modelli non risponde")
        return models.offered(config.model, server)

    @app.get("/repos", dependencies=auth)
    async def repos() -> dict:
        try:
            return {"repos": list_repos(config.workspace_root, config.allow_work)}
        except ManifestError as err:
            raise error(500, "bad_manifest", str(err)) from err

    @app.get("/branches", dependencies=auth)
    async def branches(request: Request, repo: Annotated[str, Query(min_length=1, max_length=1000)]) -> dict:
        """The work left on `origin`: its `wip/` and `agent/` branches, after a fetch."""
        runner: Runner = request.app.state.runner
        path = await validate_repo(repo)
        async with runner.lock(path):
            fetch_error = await base.update(path)
            fetched = fetch_error is None
            default, found = await base.work_branches(path, runner.declared_branch(path), fetched)
        return {"repo": str(path.relative_to(config.workspace_root)), "default": default, "fetched": fetched,
                "fetch_error": fetch_error, "branches": found}

    @app.post("/jobs", status_code=202, dependencies=auth)
    async def create_job(body: JobRequest, request: Request) -> dict:
        store: Store = request.app.state.store
        runner: Runner = request.app.state.runner
        spec = config.clis.get(body.cli)
        if spec is None:
            raise error(422, "unknown_cli", f"CLI non configurata: {body.cli}")
        if not spec.available:
            raise error(422, "cli_unavailable", f"il wrapper di {body.cli} non è eseguibile")
        if body.offline and not spec.sandbox:
            raise error(422, "offline_unsupported", f"offline vale solo per una CLI con sandbox: {body.cli} non lo è")
        if body.model is not None:
            if not spec.local:
                raise error(422, "model_unsupported", f"il modello si sceglie solo per una CLI con local: {body.cli} non lo è")
            assert config.model  # a CLI with `local` wants `[model]`
            try:
                models.check(config.model, await models.ask(config.model), body.model)
            except models.Unusable as err:
                raise error(err.status, err.code, str(err)) from None
        repo = await validate_repo(body.repo)
        if body.test_command is not None:
            allowed = [list(cmd) for cmd in config.test_commands.get(repo, ())]
            if body.test_command not in allowed:
                raise error(422, "test_command_not_allowed", "test_command non è fra i comandi configurati per questo repo")
        if body.base_ref is not None:
            found = gitops.valid_ref(body.base_ref) and await base.known(repo, body.base_ref)
            if not found and gitops.valid_ref(body.base_ref):  # it may be new on the remote
                async with runner.lock(repo):
                    await base.update(repo)
                    found = await base.known(repo, body.base_ref)
            if not found:
                raise error(422, "bad_base_ref", "base_ref non è un commit di questo repository")
        if body.project is not None:
            found = False
            if config.projects_repo is not None:
                async with runner.lock(config.projects_repo):  # not in the middle of a pull
                    found = has_project(config.projects_repo, body.project)
            if not found:
                raise error(422, "project_not_found", "progetto inesistente")
        minutes = config.max_minutes_per_job
        if body.limits and body.limits.minutes is not None:
            if body.limits.minutes > config.max_minutes_per_job:
                raise error(422, "limit_too_high", f"minutes supera il tetto del runner ({config.max_minutes_per_job})")
            minutes = body.limits.minutes
        day = today()
        if store.count_day(body.cli, day) >= config.max_jobs_per_day_per_cli:
            raise error(429, "daily_limit", f"raggiunto il limite di {config.max_jobs_per_day_per_cli} job al giorno per {body.cli}")
        job_id = uuid.uuid4().hex[:12]
        store.create_job({
            "id": job_id, "cli": body.cli, "repo": str(repo.relative_to(config.workspace_root)), "brief": body.brief,
            "base_ref": body.base_ref, "test_command": body.test_command, "minutes": minutes,
            "status": "submitted", "day": day, "created_at": now(), "branch": f"agent/{job_id}",
            "project": body.project, "offline": body.offline, "model": body.model,
        })
        store.add_event(job_id, "status", {"status": "submitted"})
        runner.schedule()
        job = store.get(job_id)
        assert job is not None
        return {"job_id": job_id, "status": job["status"]}

    @app.get("/jobs", dependencies=auth)
    async def list_jobs(request: Request, status: Annotated[str | None, Query()] = None) -> list[dict]:
        if status is not None and status not in STATUSES:
            raise error(422, "bad_status", f"status ammessi: {', '.join(STATUSES)}")
        return [summary(job) for job in request.app.state.store.list(status)]

    @app.get("/jobs/{job_id}", dependencies=auth)
    async def job_detail(request: Request, job_id: str) -> dict:
        job = get_job(request, job_id)
        store: Store = request.app.state.store
        return {**summary(job), "brief": job["brief"], "result": job["result"], "notes": store.notes(job_id),
                "events": store.events(job_id)}

    @app.get("/jobs/{job_id}/stream", dependencies=auth)
    async def stream(
        request: Request, job_id: str, last_event_id: Annotated[int, Header(alias="Last-Event-ID")] = 0,
    ) -> StreamingResponse:
        get_job(request, job_id)
        store: Store = request.app.state.store
        return StreamingResponse(events(store, job_id, last_event_id), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache"})

    @app.post("/jobs/{job_id}/notes", status_code=202, dependencies=auth)
    async def add_note(request: Request, job_id: str, body: NoteRequest) -> dict:
        job = get_job(request, job_id)
        runner: Runner = request.app.state.runner
        if job["status"] in TERMINAL:
            raise error(409, "job_finished", "il job è finito")
        if runner.finishing(job_id):
            raise error(409, "job_finishing", "il job sta chiudendo: diff e test in corso")
        note_id, mode = runner.note(job, body.text)
        return {"job_id": job_id, "note_id": note_id, "mode": mode}

    @app.post("/jobs/{job_id}/cancel", status_code=202, dependencies=auth)
    async def cancel(request: Request, job_id: str) -> dict:
        job = get_job(request, job_id)
        if job["status"] in TERMINAL:
            raise error(409, "job_finished", "il job è finito")
        status = request.app.state.runner.cancel(job)
        return {"job_id": job_id, "status": status, "cancel_requested": True}

    @app.post("/jobs/{job_id}/publish", dependencies=auth)
    async def publish(request: Request, job_id: str) -> dict:
        """Push the job's branch, and only that ref, to the same name on `origin`. Never forced."""
        job = get_job(request, job_id)
        runner: Runner = request.app.state.runner
        store: Store = request.app.state.store
        if job["status"] not in TERMINAL:
            raise error(409, "job_running", "il lavoro non è finito")
        if not (job["result"] or {}).get("commit"):
            raise error(409, "nothing_to_publish", "il lavoro non ha fatto nessun commit: non c'è niente da pubblicare")
        repo = runner.repo_path(job)
        async with runner.lock(repo):
            job = get_job(request, job_id)  # the branch may have been deleted while we waited for the lock
            branch = job["branch"]
            if job["branch_deleted"] or not await gitops.branch_exists(repo, branch):
                raise error(404, "branch_not_found", "il ramo del job non esiste")
            remote = await gitops.origin_url(repo)
            if remote is None:
                raise error(409, "no_remote", "il repository non ha un remoto origin")
            try:
                await gitops.push_branch(repo, branch)
            except gitops.GitTimeout as err:
                raise error(502, "publish_failed", gitops.strip_credentials(str(err))) from None
            except gitops.GitError as err:
                reason = gitops.strip_credentials(str(err))
                if "rejected" in err.stderr.lower():  # non-fast-forward, a hook, a protected branch
                    raise error(409, "publish_rejected", reason) from None
                raise error(502, "publish_failed", reason) from None
            first = job["published_at"] is None
            published_at = job["published_at"] or now()
            link = gitops.compare_url(remote, job["base_sha"], branch)
            if first:
                store.update(job_id, published_at=published_at)
                store.add_event(job_id, "published", {"remote": remote, "compare_url": link})
        return {"job_id": job_id, "branch": branch, "remote": remote, "compare_url": link, "published_at": published_at}

    @app.delete("/jobs/{job_id}/branch", dependencies=auth)
    async def delete_branch(request: Request, job_id: str) -> dict:
        job = get_job(request, job_id)
        runner: Runner = request.app.state.runner
        if job["status"] not in TERMINAL:
            raise error(409, "job_running", "il ramo si cancella solo a job finito")
        repo = runner.repo_path(job)
        remote_deleted: bool | None = None
        remote_error: str | None = None
        async with runner.lock(repo):
            await gitops.remove_worktree(repo, runner.worktree(job_id))
            if job["branch_deleted"] or not await gitops.branch_exists(repo, job["branch"]):
                raise error(404, "branch_not_found", "il ramo del job non esiste")
            if job["published_at"]:  # the remote branch first; if it stays, the local one goes anyway
                remote_deleted, remote_error = await delete_remote(repo, job["branch"])
            await gitops.delete_branch(repo, job["branch"])
        request.app.state.store.update(job_id, branch_deleted=1)
        request.app.state.store.add_event(job_id, "branch_deleted", {
            "branch": job["branch"], "remote_deleted": remote_deleted, "remote_error": remote_error})
        return {"job_id": job_id, "branch": job["branch"], "deleted": True,
                "remote_deleted": remote_deleted, "remote_error": remote_error}

    def projects_of(request: Request) -> Projects:
        if config.projects_repo is None:
            raise error(404, "projects_disabled", "i progetti non sono configurati sul runner (projects_repo)")
        return Projects(config, request.app.state.runner)

    @app.get("/projects", dependencies=auth)
    async def list_projects(request: Request) -> dict:
        return await projects_of(request).list_projects()

    @app.post("/projects", status_code=201, dependencies=auth)
    async def create_project(request: Request, body: ProjectCreate) -> dict:
        return await projects_of(request).create(body.slug, body.title, body.goal)

    @app.delete("/projects/{slug}", dependencies=auth)
    async def delete_project(request: Request, slug: str) -> dict:
        return await projects_of(request).delete(slug)

    @app.get("/projects/{slug}/files", dependencies=auth)
    async def project_files(request: Request, slug: str) -> dict:
        return await projects_of(request).list_files(slug)

    @app.get("/projects/{slug}/files/{path:path}", dependencies=auth)
    async def read_project_file(request: Request, slug: str, path: str, fresh: bool = False) -> dict:
        return await projects_of(request).read_file(slug, path, fresh)

    @app.put("/projects/{slug}/files/{path:path}", dependencies=auth)
    async def write_project_file(request: Request, slug: str, path: str, body: FilePut) -> dict:
        written = await projects_of(request).write_file(
            slug, path, body.content, body.message, body.etag, "etag" in body.model_fields_set,
        )
        return {"path": written.path, "etag": written.etag, "commit": written.commit, "created": written.created,
                "pushed": written.pushed, "push_error": written.push_error}

    return app


async def events(store: Store, job_id: str, after: int) -> AsyncIterator[str]:
    """Replay the events after `after`, then follow the job live. A finished job ends the stream with one
    `job` event; a job already finished when the stream opens sends only that."""
    job = store.get(job_id)
    assert job is not None
    if job["status"] in TERMINAL:
        yield sse("job", summary(job))
        return
    queue: asyncio.Queue[dict] = asyncio.Queue()

    def listener(event: dict) -> None:
        if event["job_id"] == job_id:
            queue.put_nowait(event)

    store.listeners.append(listener)
    try:
        last = after
        while True:
            for event in store.events(job_id, after=last):
                yield sse(event["kind"], {**event["data"], "ts": event["ts"]}, event["id"])
                last = event["id"]
            job = store.get(job_id)
            assert job is not None
            if job["status"] in TERMINAL:
                yield sse("job", summary(job))
                return
            try:
                await asyncio.wait_for(queue.get(), KEEPALIVE_SECONDS)
            except TimeoutError:
                yield ": keepalive\n\n"
            while not queue.empty():  # the store is the source; the queue only wakes the stream
                queue.get_nowait()
    finally:
        store.listeners.remove(listener)
