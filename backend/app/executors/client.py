"""Il client HTTP del runner (docs/tasks/T5A_CONTRACT.md, punto 1; l'API è in runner/agent_runner/api.py).

Ogni chiamata ha il token in `X-Runner-Token` e un timeout corto. Un errore di rete è `RunnerUnreachable`; una risposta
d'errore del runner è `RunnerError` con lo `status` HTTP e il `code` del suo `detail`.
"""
from typing import Any, Dict, List, Optional
from urllib.parse import quote

import httpx

from app.core import runtime_settings
from app.projects import names

INFO_TIMEOUT = 3.0
READ_TIMEOUT = 10.0
FRESH_READ_TIMEOUT = 30.0
WRITE_TIMEOUT = 15.0
# Una pubblicazione è un push (60 s al massimo sul runner, T5B_CONTRACT 1); lo stesso vale per eliminare un ramo pubblicato
PUBLISH_TIMEOUT = 70.0
# L'elenco dei rami fa prima un fetch dal remoto (T7_1_CONTRACT, 2.3)
BRANCHES_TIMEOUT = 45.0
# L'elenco dei modelli lo chiede al server dei modelli, che ha 3 s per rispondere (T7_4_CONTRACT, 4.1)
MODELS_TIMEOUT = 5.0
# Una scrittura nel repository dei progetti fa pull, commit e push (20 s + 30 s al massimo, T4A_CONTRACT 1.4)
PROJECT_WRITE_TIMEOUT = 60.0

# "Nessun etag": la scrittura non controlla il file di prima (`None` vuol dire "il file non deve esistere")
NO_ETAG: Any = object()

# Il trasporto di httpx: solo i test lo sostituiscono (con un runner finto, senza rete)
TRANSPORT: Optional[httpx.BaseTransport] = None


class RunnerError(Exception):
    """Il runner ha risposto con un errore (o non si è capito): `status` HTTP e `code` del runner, se ci sono."""

    def __init__(self, message: str, status: Optional[int] = None, code: Optional[str] = None,
                 detail: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.status, self.code = status, code
        self.detail = detail or {}  # il `detail` del runner (un conflitto porta l'etag attuale)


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
            extra: Dict[str, Any] = {}
            try:
                detail = response.json().get("detail")
                if isinstance(detail, dict):
                    code, message, extra = detail.get("code"), detail.get("message"), detail
            except (ValueError, AttributeError):
                pass
            raise RunnerError(message or f"Il runner ha risposto {response.status_code}.", response.status_code, code, extra)
        try:
            return response.json()
        except ValueError:
            raise RunnerError("Risposta del runner non valida.", response.status_code) from None

    def info(self, timeout: float = INFO_TIMEOUT) -> Dict[str, Any]:
        return self._call("GET", "/info", timeout)

    def repos(self) -> List[Dict[str, Any]]:
        return self._call("GET", "/repos", READ_TIMEOUT).get("repos") or []

    def branches(self, repo: str) -> Dict[str, Any]:
        """I rami `wip/` e `agent/` di `origin`, con quanto distano da quello di default (T7_1_CONTRACT, 2.3)."""
        return self._call("GET", f"/branches?repo={quote(repo, safe='')}", BRANCHES_TIMEOUT)

    def models(self) -> Dict[str, Any]:
        """I modelli che un lavoro di una CLI con il modello in casa può chiedere: `models` (`name`, `context`, `loaded`,
        `configured`), `default` (quello di un lavoro senza richiesta) e `in_use` (il modello grande caricato)."""
        return self._call("GET", "/models", MODELS_TIMEOUT)

    def create_job(self, cli: str, repo: str, brief: str, minutes: Optional[int] = None, base_ref: Optional[str] = None,
                   project: Optional[str] = None, offline: bool = False, model: Optional[str] = None) -> Dict[str, Any]:
        """`base_ref`: il ramo da cui partire; `project`: lo slug del progetto, la cui cartella l'area protetta mostra;
        `offline`: nell'area protetta niente rete tranne il modello; `model`: il modello di una CLI con il modello in casa
        (senza, lo sceglie il runner)."""
        body: Dict[str, Any] = {"cli": cli, "repo": repo, "brief": brief}
        if base_ref:
            body["base_ref"] = base_ref
        if project:
            body["project"] = project
        if offline:
            body["offline"] = True
        if model:
            body["model"] = model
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
        return self._call("DELETE", f"/jobs/{job_id}/branch", PUBLISH_TIMEOUT)

    def publish(self, job_id: str) -> Dict[str, Any]:
        """Il push del ramo del job su `origin` (T5B_CONTRACT, punto 1): `remote`, `compare_url` e `published_at`."""
        return self._call("POST", f"/jobs/{job_id}/publish", PUBLISH_TIMEOUT)

    # --- I progetti (T4A_CONTRACT, punto 1.3) ------------------------------------------------------------

    @staticmethod
    def _project_url(slug: str, path: Optional[str] = None) -> str:
        """`/projects/{slug}[/files[/{path}]]`: slug e percorso si controllano qui, prima di metterli in un indirizzo."""
        problem = names.slug_problem(slug)
        if problem:
            raise RunnerError(problem, 422, "bad_slug")
        if path is None:
            return f"/projects/{slug}/files"
        problem = names.path_problem(path)
        if problem:
            raise RunnerError(problem, 422, "bad_path")
        return f"/projects/{slug}/files/{quote(path, safe='/')}"

    def projects(self) -> Dict[str, Any]:
        return self._call("GET", "/projects", READ_TIMEOUT)

    def create_project(self, slug: str, title: str, goal: str) -> Dict[str, Any]:
        if names.slug_problem(slug):
            raise RunnerError(names.slug_problem(slug) or "", 422, "bad_slug")
        return self._call("POST", "/projects", PROJECT_WRITE_TIMEOUT, {"slug": slug, "title": title, "goal": goal})

    def delete_project(self, slug: str) -> Dict[str, Any]:
        """Toglie la cartella del progetto, con un commit e un push (T7_1_CONTRACT, 2.4)."""
        if names.slug_problem(slug):
            raise RunnerError(names.slug_problem(slug) or "", 422, "bad_slug")
        return self._call("DELETE", f"/projects/{slug}", PROJECT_WRITE_TIMEOUT)

    def project_files(self, slug: str) -> Dict[str, Any]:
        return self._call("GET", self._project_url(slug), READ_TIMEOUT)

    def project_file(self, slug: str, path: str, fresh: bool = False) -> Dict[str, Any]:
        """`fresh`: il runner aggiorna prima la sua copia dal remoto (di suo la rilegge ogni 30 s): un'altra macchina può
        aver appena scritto."""
        url = self._project_url(slug, path)
        return self._call("GET", f"{url}?fresh=true", FRESH_READ_TIMEOUT) if fresh else self._call("GET", url, READ_TIMEOUT)

    def write_project_file(self, slug: str, path: str, content: str, message: Optional[str] = None,
                           etag: Any = NO_ETAG) -> Dict[str, Any]:
        """`etag`: omesso, nessun controllo; `None`, il file non deve esistere; una stringa, il file deve avere quell'etag."""
        body: Dict[str, Any] = {"content": content}
        if message:
            body["message"] = message
        if etag is not NO_ETAG:
            body["etag"] = etag
        return self._call("PUT", self._project_url(slug, path), PROJECT_WRITE_TIMEOUT, body)


def from_settings() -> RunnerClient:
    """Il client con indirizzo e token delle impostazioni; `RunnerError` se mancano."""
    snap = runtime_settings.snapshot("executors")
    url, token = snap.value("runner_url"), snap.secret("runner_token")
    if not url or not token:
        raise RunnerError("Il runner non è configurato: indirizzo o token mancanti.")
    return RunnerClient(url, token)
