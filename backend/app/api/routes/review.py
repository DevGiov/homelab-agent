"""La revisione di sé (docs/review/REVIEW_DESIGN.md). Le proposte che trova stanno con le altre (`/v1/proposals`)."""
from typing import Any, Dict

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, StrictBool

from app.api.deps import verify_api_key
from app.perception import pipeline
from app.review import service

router = APIRouter(tags=["review"], dependencies=[Depends(verify_api_key)])


class ReviewSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: StrictBool


@router.get("/v1/review")
def get_review() -> Dict[str, Any]:
    return service.status()


@router.post("/v1/review", status_code=202)
def post_review() -> Dict[str, Any]:
    """Rilegge adesso le conversazioni: lo fa il lavoratore, una alla volta."""
    reason = service.request()
    if reason:
        return {"started": False, "reason": reason}
    pipeline.wake()
    return {"started": True}


@router.put("/v1/review")
def put_review(body: ReviewSettings) -> Dict[str, Any]:
    service.set_enabled(body.enabled)
    return service.status()
