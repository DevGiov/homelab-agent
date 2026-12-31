from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

from app import startup
from app.api.deps import limiter
from app.api.routes import (
    approvals,
    auth,
    brief,
    chat,
    connectors,
    devices,
    executors,
    guest,
    kb,
    mcp,
    media,
    memory,
    metrics,
    notes,
    perception,
    projects,
    providers,
    review,
    roles,
    security,
    system,
    tasks,
    thread_context,
    threads,
    trips,
    ui,
    uploads,
    voice,
)
from app.api.routes import settings as settings_routes
from app.automations.routes import router as automations_router
from app.automations.routes import webhook_router as automations_webhook_router
from app.calendar.router import router as calendar_router
from app.core.config import settings


@asynccontextmanager
async def lifespan(app: FastAPI):
    startup.start()
    yield
    startup.stop()


api = FastAPI(
    title="Personal Agent API",
    description="Personal assistant: LangGraph agent with MCP tools, SQLite memory and checkpoints",
    version="1.0",
    lifespan=lifespan,
    # L'elenco delle API si vede solo in sviluppo: lì non passa nessun controllo di accesso
    **({} if settings.allow_insecure else {"docs_url": None, "redoc_url": None, "openapi_url": None}),
)

# --- Fase 0.1: CORS ristretto alle origini configurate ---
api.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class SafeAnswers:
    """Il browser manda il cookie anche a chi apre l'indirizzo di un file: aperto così, un file non è mai una pagina di
    questa installazione (niente script, origine isolata) e il suo tipo non si indovina."""

    HEADERS = ((b"x-content-type-options", b"nosniff"), (b"content-security-policy", b"sandbox; default-src 'none'"))

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope["path"].startswith("/v1/"):
            await self.app(scope, receive, send)
            return

        async def with_headers(message):
            if message["type"] == "http.response.start":
                present = {name.lower() for name, _ in message.get("headers", ())}
                message = {**message, "headers": [*message.get("headers", ()), *(h for h in self.HEADERS if h[0] not in present)]}
            await send(message)

        await self.app(scope, receive, with_headers)


class BodyLimit:
    """Il corpo si legge prima di sapere chi chiama: oltre il limite ci si ferma, senza tenerlo in memoria."""

    MAX_BYTES = 64 * 1024 * 1024  # poco più di quanto passa il proxy del frontend

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        declared = next((value for name, value in scope["headers"] if name == b"content-length"), b"0")
        if not declared.isdigit() or int(declared) > self.MAX_BYTES:
            await JSONResponse({"detail": "Richiesta troppo grande."}, status_code=413)(scope, receive, send)
            return
        seen = 0

        async def limited():
            nonlocal seen
            message = await receive()
            seen += len(message.get("body", b""))
            if seen > self.MAX_BYTES:
                raise HTTPException(status_code=413, detail="Richiesta troppo grande.")
            return message

        await self.app(scope, limited, send)


api.add_middleware(SafeAnswers)
api.add_middleware(BodyLimit)
api.state.limiter = limiter
api.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

for module in (auth, roles, guest, system, providers, settings_routes, chat, uploads, kb, threads, tasks, executors, projects, approvals, security, memory, mcp, connectors, metrics, thread_context, brief, media, voice, devices, perception, notes, review, ui, trips):
    api.include_router(module.router)
api.include_router(voice.call_router)
api.include_router(devices.device_router)
api.include_router(perception.observations_router)
api.include_router(automations_webhook_router)
api.include_router(automations_router)
api.include_router(calendar_router)
