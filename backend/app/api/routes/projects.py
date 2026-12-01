"""I progetti per la Web UI (docs/tasks/T4A_CONTRACT.md, punto 4): elenco, creazione, stato, fasi e i file della cartella nel
repository dei progetti del runner. Gli errori hanno la forma `{"detail": {"code", "message", ...}}`."""
from typing import Annotated, Any, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, StringConstraints

from app.api.deps import verify_api_key
from app.executors import client
from app.projects import execution, plan, service
from app.projects.service import ProjectError

router = APIRouter(tags=["projects"])

Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


def _raise(e: ProjectError):
    raise HTTPException(status_code=e.status, detail=e.detail) from e


class NewProject(BaseModel):
    title: Title
    slug: Optional[str] = None
    goal: Annotated[str, StringConstraints(max_length=20000)] = ""
    code_repo: Optional[str] = None
    code_branch: Optional[Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]] = None
    allow_exit: bool = False


class ProjectPatch(BaseModel):
    title: Optional[Title] = None
    phase: Optional[str] = None
    code_repo: Optional[str] = None
    code_branch: Optional[Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]] = None


class PlanBody(BaseModel):
    # Le voci si validano a mano (422 `bad_plan` con il motivo), non da pydantic
    items: Any


class FileWrite(BaseModel):
    content: str
    # Assente: nessun controllo; null: il file non deve esistere; una stringa: l'etag che il file deve avere
    etag: Optional[str] = None
    allow_exit: bool = False


@router.get("/v1/projects", dependencies=[Depends(verify_api_key)])
def list_projects():
    """`{"available", "reason", "repo", "projects": [ProjectSummary]}` (`repo`: il repository dei progetti del runner, o null).
    Le righe ci sono anche se i progetti non sono disponibili."""
    return service.list_projects()


@router.post("/v1/projects", status_code=201, dependencies=[Depends(verify_api_key)])
def create_project(body: NewProject):
    """201 con il `ProjectSummary`. 409 `projects_unavailable`, `project_exists`, `flow_denied`; 422 `bad_slug`,
    `unknown_repo`; 502 `runner_unreachable`."""
    try:
        return service.create(body.title, body.goal, body.slug, body.code_repo, body.code_branch, body.allow_exit)
    except ProjectError as e:
        _raise(e)


@router.get("/v1/projects/{slug}", dependencies=[Depends(verify_api_key)])
def get_project(slug: str):
    """Il `ProjectSummary` con `files` (o `files_error`), i `tasks` e gli ultimi 50 `events`. 404 `project_not_found`."""
    try:
        return service.detail(slug)
    except ProjectError as e:
        _raise(e)


@router.patch("/v1/projects/{slug}", dependencies=[Depends(verify_api_key)])
def patch_project(slug: str, body: ProjectPatch):
    """Titolo, fase, repository e ramo di codice, dalla Web UI. 422 `use_approve` con `phase: "approved"`."""
    try:
        return service.patch(slug, {k: getattr(body, k) for k in body.model_fields_set})
    except ProjectError as e:
        _raise(e)


@router.post("/v1/projects/{slug}/approve", dependencies=[Depends(verify_api_key)])
def approve_project(slug: str):
    """Il piano si approva: con dei lavori il progetto va in `running` e i lavori partono; senza resta `approved`. Da
    `approved` con dei lavori riparte (dopo `stop`). 409 `already_approved` se non c'è niente da avviare."""
    try:
        return service.approve(slug)
    except ProjectError as e:
        _raise(e)


@router.get("/v1/projects/{slug}/approve-check", dependencies=[Depends(verify_api_key)])
def approve_check(slug: str):
    """`{"items", "external", "exits_above_internal", "secrets"}`: ciò che l'utente sta per approvare (T4B_CONTRACT)."""
    try:
        return execution.approve_check(slug)
    except ProjectError as e:
        _raise(e)


@router.put("/v1/projects/{slug}/plan", dependencies=[Depends(verify_api_key)])
def put_plan(slug: str, body: PlanBody):
    """Sostituisce l'intero piano (`{"items": [...]}`): `{"items": [righe complete]}`. 409 `plan_locked` dall'approvazione in
    poi; 422 `bad_plan` con il motivo."""
    try:
        return {"items": plan.set_plan(slug, body.items)}
    except ProjectError as e:
        _raise(e)


@router.post("/v1/projects/{slug}/thread", dependencies=[Depends(verify_api_key)])
def project_thread(slug: str):
    """`{"thread_id"}`: la conversazione del progetto, creata alla prima chiamata."""
    try:
        return {"thread_id": execution.ensure_thread(slug)}
    except ProjectError as e:
        _raise(e)


@router.post("/v1/projects/{slug}/items/{item_id}/retry", dependencies=[Depends(verify_api_key)])
def retry_item(slug: str, item_id: str):
    """Un lavoro fallito o annullato torna `planned` e il piano va avanti: la riga del lavoro. 409 `not_running`."""
    try:
        return execution.retry(slug, item_id)
    except ProjectError as e:
        _raise(e)


@router.post("/v1/projects/{slug}/items/{item_id}/skip", dependencies=[Depends(verify_api_key)])
def skip_item(slug: str, item_id: str):
    """Un lavoro da fare, fallito o annullato si salta e il piano va avanti: la riga del lavoro. 409 `not_running`."""
    try:
        return execution.skip(slug, item_id)
    except ProjectError as e:
        _raise(e)


@router.post("/v1/projects/{slug}/stop", dependencies=[Depends(verify_api_key)])
def stop_project(slug: str):
    """Ferma l'esecuzione: i task dei lavori in corso si annullano e la fase torna `approved` (il `ProjectSummary`)."""
    try:
        return execution.stop(slug)
    except ProjectError as e:
        _raise(e)


@router.get("/v1/projects/{slug}/files/{path:path}", dependencies=[Depends(verify_api_key)])
def get_project_file(slug: str, path: str):
    """`{"path", "content", "size", "etag"}` dal runner."""
    try:
        return service.read_file(slug, path)
    except ProjectError as e:
        _raise(e)


@router.put("/v1/projects/{slug}/files/{path:path}", dependencies=[Depends(verify_api_key)])
def put_project_file(slug: str, path: str, body: FileWrite):
    """Scrive il file attraverso il runner (commit e push), con il controllo delle uscite. Gli errori del runner passano con
    lo stesso status e `code` (409 `conflict` con l'`etag` attuale)."""
    etag: Any = body.etag if "etag" in body.model_fields_set else client.NO_ETAG
    try:
        return service.write_file(slug, path, body.content, "user", etag, None, body.allow_exit)
    except ProjectError as e:
        _raise(e)
