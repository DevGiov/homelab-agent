"""Gli appunti (docs/tasks/T7_3_CONTRACT.md, punto 5): leggerli, scriverli, portarli in un progetto, cercare adesso i
progetti che ne nascono. Tutte dietro `verify_api_key`."""
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import verify_api_key
from app.executors.service import ExecutorError
from app.notes import service, store, suggest
from app.perception import pipeline

router = APIRouter(tags=["notes"], dependencies=[Depends(verify_api_key)])


def _call(fn, *args, **kwargs):
    """I rifiuti di appunti, progetti e runner, nella forma di sempre."""
    try:
        return fn(*args, **kwargs)
    except ExecutorError as e:
        raise HTTPException(status_code=e.status, detail=e.detail) from e


class NewNote(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str


class NoteChanges(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: Optional[str] = None
    status: Optional[Literal["open", "archived"]] = None


class NotesProject(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note_ids: List[str] = Field(min_length=1, max_length=200)
    title: str
    goal: str = ""
    allow_exit: bool = False


@router.get("/v1/notes")
def get_notes(status: Literal["open", "used", "archived", "all"] = "open", query: str = Query("", max_length=200),
              limit: int = Query(100, ge=1, le=200), offset: int = Query(0, ge=0)) -> Dict[str, Any]:
    """Dal più recente."""
    notes, total = store.search(None if status == "all" else status, query.split(), limit, offset)
    return {"notes": [service.view(n) for n in notes], "total": total}


@router.post("/v1/notes", status_code=201)
def post_note(body: NewNote, response: Response) -> Dict[str, Any]:
    note, created = _call(service.add_typed, body.text)
    if not created:
        response.status_code = 200
    return {"note": service.view(note), "created": created}


@router.patch("/v1/notes/{note_id}")
def patch_note(note_id: str, changes: NoteChanges) -> Dict[str, Any]:
    return service.view(_call(service.edit, note_id, changes.text, changes.status))


@router.delete("/v1/notes/{note_id}", status_code=204)
def delete_note(note_id: str) -> None:
    _call(service.delete, note_id)


@router.post("/v1/notes/project", status_code=201)
def post_notes_project(body: NotesProject) -> Dict[str, Any]:
    """Un progetto dagli appunti scelti a mano. 409 `flow_denied` (con `can_override`) se sono più che `internal`: si
    rimanda con `allow_exit`."""
    return {"project": _call(service.project_from_notes, body.note_ids, body.title, body.goal, body.allow_exit)}


@router.post("/v1/notes/suggest", status_code=202)
def post_suggest() -> Dict[str, Any]:
    """Cerca adesso i progetti negli appunti: la ricerca la fa il lavoratore, le proposte compaiono con le altre."""
    reason = suggest.request()
    if reason:
        return {"started": False, "reason": reason}
    pipeline.wake()
    return {"started": True}
