"""Gli esecutori esterni per la Web UI (docs/tasks/T5A_CONTRACT.md, punto 7): lo stato di CLI e limiti, e i repository del
runner. Con la sezione `executors` non pronta `GET /v1/executors` non chiama il runner."""
from fastapi import APIRouter, Depends, HTTPException

from app.api.deps import verify_api_key
from app.executors import service
from app.executors.service import ExecutorError

router = APIRouter(tags=["executors"])


@router.get("/v1/executors", dependencies=[Depends(verify_api_key)])
def get_executors():
    """`{"ready", "clis": [{id, name, enabled, available, running, today, commands, resume, local}], "limits",
    "runner": {reachable, error}}`."""
    return service.overview()


@router.get("/v1/executors/repos", dependencies=[Depends(verify_api_key)])
def get_repos():
    """`{"repos": [{path, branch, kind}]}` come li dà il runner. 409 `executors_disabled`, 502 `runner_unreachable`."""
    try:
        return {"repos": service.repos()}
    except ExecutorError as e:
        raise HTTPException(status_code=e.status, detail=e.detail) from e


@router.get("/v1/executors/models", dependencies=[Depends(verify_api_key)])
def get_models():
    """I modelli per le CLI con il modello in casa: `{"models": [{name, context, loaded, configured}], "default", "in_use",
    "reason"}`. Con il runner spento o senza il server dei modelli l'elenco è vuoto e `reason` dice perché."""
    return service.models()


@router.get("/v1/executors/branches", dependencies=[Depends(verify_api_key)])
def get_branches(repo: str):
    """I rami `wip/` e `agent/` di un repository, come li dà il runner: `{"repo", "default", "fetched", "fetch_error",
    "branches": [{name, sha, date, subject, ahead, behind}]}`. 409 `executors_disabled`, 502 `runner_unreachable`, o
    l'errore del runner sul repository."""
    try:
        return service.branches(repo)
    except ExecutorError as e:
        raise HTTPException(status_code=e.status, detail=e.detail) from e
