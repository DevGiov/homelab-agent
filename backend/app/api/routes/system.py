"""Health, stato dei servizi e audit log."""
import asyncio
from typing import Optional
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends

from app.api.deps import verify_api_key
from app.core.config import settings
from app.security import audit_log

router = APIRouter(tags=["system"])


@router.get("/v1/health")
async def health():
    return {"status": "ok"}

@router.get("/v1/status", dependencies=[Depends(verify_api_key)])
async def status():
    """Health check aggregato dei servizi esterni (Fase 1.4). Mai bloccante."""
    import httpx

    from app.llm import providers
    from app.mcp import config as mcp_config

    def _llamacpp_url() -> str:
        try:
            return providers.get_provider("llamacpp").base_url.rstrip("/")
        except Exception:
            return settings.llama_cpp_url.rstrip("/")

    def _origin(url: str) -> str:
        parts = urlsplit(url)
        return f"{parts.scheme}://{parts.netloc}"

    async def _ping(name: str, url: str, headers: dict = None):
        try:
            async with httpx.AsyncClient(timeout=3.0, follow_redirects=True) as client:
                res = await client.get(url, headers=headers)
                return {"name": name, "url": url, "ok": res.status_code == 200, "status_code": res.status_code}
        except Exception as e:
            return {"name": name, "url": url, "ok": False, "error": str(e)[:120]}

    metamcp_url = mcp_config.connection().url  # vuoto = nessun server predefinito
    results = await asyncio.gather(
        _ping("llamacpp", f"{_llamacpp_url()}/models"),
        *([_ping("metamcp", _origin(metamcp_url))] if metamcp_url else []),
        return_exceptions=True,
    )
    services = [r for r in results if isinstance(r, dict)]
    def _providers_health() -> dict:
        # I provider utilizzabili (dal .env e dalla UI), con l'indirizzo di adesso
        return {name: providers.get_provider(name).health() for name in providers.registered_provider_names()}

    providers_status = await asyncio.to_thread(_providers_health)
    return {
        "status": "ok" if all(s["ok"] for s in services) else "degraded",
        "services": services,
        "providers": providers_status,
    }


@router.get("/v1/audit", dependencies=[Depends(verify_api_key)])
async def get_audit_log(limit: int = 100, thread_id: Optional[str] = None):
    """Restituisce le ultime voci dell'audit log dei tool call (Fase 0.4)."""
    limit = max(1, min(limit, 500))
    return {"entries": audit_log.get_recent(limit=limit, thread_id=thread_id)}
