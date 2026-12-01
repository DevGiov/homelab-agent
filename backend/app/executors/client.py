"""Il client HTTP del runner (docs/tasks/T5A_CONTRACT.md, punto 1; l'API è in runner/agent_runner/api.py).

Ogni chiamata ha il token in `X-Runner-Token` e un timeout corto. Un errore di rete è `RunnerUnreachable`; una risposta
d'errore del runner è `RunnerError` con lo `status` HTTP e il `code` del suo `detail`.
"""
from typing import Any, Dict, List, Optional

import httpx

from app.core import runtime_settings

INFO_TIMEOUT = 3.0
READ_TIMEOUT = 10.0
WRITE_TIMEOUT = 15.0

# Il trasporto di httpx: solo i test lo sostituiscono (con un runner finto, senza rete)
TRANSPORT: Optional[httpx.BaseTransport] = None


class RunnerError(Exception):
    """Il runner ha risposto con un errore (o non si è capito): `status` HTTP e `code` del runner, se ci sono."""

    def __init__(self, message: str, status: Optional[int] = None, code: Optional[str] = None):
        super().__init__(message)
        self.status, self.code = status, code


class RunnerUnreachable(RunnerError):
    """Il runner non risponde: rete, indirizzo o tempo scaduto."""


class RunnerClient:
    def __init__(self, url: str, token: str):
        self.url = url.rstrip("/")
        self.token = token

    def _call(self, method: str, path: str, timeout: float, body: Optional[Dict[str, Any]] = None) -> Any:
        try:
            with httpx.Client(base_url=self.url, headers={"X-Runner-Token": self.token}, timeout=timeout,
                              transport=TRANSPORT, follow_redirects=False) as http:
                response = http.request(method, path, json=body)
        except httpx.HTTPError as e:
            # Il testo dell'errore di httpx non porta le intestazioni, quindi nemmeno il token
            raise RunnerUnreachable(f"Il runner non risponde ({type(e).__name__}).") from None
        if response.status_code >= 400:
            code = message = None
            try:
                detail = response.json().get("detail")
                if isinstance(detail, dict):
                    code, message = detail.get("code"), detail.get("message")
            except (ValueError, AttributeError):
                pass
            raise RunnerError(message or f"Il runner ha risposto {response.status_code}.", response.status_code, code)
        try:
            return response.json()
        except ValueError:
            raise RunnerError("Risposta del runner non valida.", response.status_code) from None

    def info(self, timeout: float = INFO_TIMEOUT) -> Dict[str, Any]:
        return self._call("GET", "/info", timeout)

    def repos(self) -> List[Dict[str, Any]]:
        return self._call("GET", "/repos", READ_TIMEOUT).get("repos") or []

    def create_job(self, cli: str, repo: str, brief: str, minutes: Optional[int] = None) -> Dict[str, Any]:
        body: Dict[str, Any] = {"cli": cli, "repo": repo, "brief": brief}
        if minutes:
            body["limits"] = {"minutes": minutes}
        return self._call("POST", "/jobs", WRITE_TIMEOUT, body)

    def job(self, job_id: str) -> Dict[str, Any]:
        return self._call("GET", f"/jobs/{job_id}", READ_TIMEOUT)

    def note(self, job_id: str, text: str) -> Dict[str, Any]:
        return self._call("POST", f"/jobs/{job_id}/notes", WRITE_TIMEOUT, {"text": text})

    def cancel(self, job_id: str) -> Dict[str, Any]:
        return self._call("POST", f"/jobs/{job_id}/cancel", WRITE_TIMEOUT)

    def delete_branch(self, job_id: str) -> Dict[str, Any]:
        return self._call("DELETE", f"/jobs/{job_id}/branch", WRITE_TIMEOUT)


def from_settings() -> RunnerClient:
    """Il client con indirizzo e token delle impostazioni; `RunnerError` se mancano."""
    snap = runtime_settings.snapshot("executors")
    url, token = snap.value("runner_url"), snap.secret("runner_token")
    if not url or not token:
        raise RunnerError("Il runner non è configurato: indirizzo o token mancanti.")
    return RunnerClient(url, token)
