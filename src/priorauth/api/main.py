"""The FastAPI app (guide ch. 9 endpoints, ch. 13 controls).

- Every route except /health needs X-API-Key = BACKEND_API_KEY and a permission
  (require(...), api/deps.py and api/permissions.py). /internal/auth/* (sign-in, Next.js
  server only) needs the key but no permission: nobody is signed in yet. The browser
  never calls this API directly: the Next.js server routes add the key.
- CORS allows only ALLOWED_ORIGINS, and only the methods and headers the frontend uses.
- POST routes are rate limited (api/limits.py).
- Every error is {"error": {"code", "message"}} (api/errors.py), never a stack trace.
- Logs: one JSON line per record in production and preview (priorauth.logs), each with the
  request_id and, on a case's routes, its case_id.
- Nothing here sends anything to a payer; the only write past the approval gate is the
  graph's save_packet, after an "approved" decision.

Run: uvicorn priorauth.api.main:app --reload --port 8080
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import uuid4

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from priorauth.api.deps import (
    CLIENT_IP_HEADER,
    REVIEWER_HEADER,
    SESSION_ID_HEADER,
    SESSION_VERSION_HEADER,
    USER_ID_HEADER,
    Runtime,
    require_api_key,
)
from priorauth.api.errors import install_error_handlers
from priorauth.api.limits import limiter
from priorauth.api.routes import (
    admin_users,
    approval,
    audit,
    cases,
    chat,
    documents,
    evaluation,
    feedback,
    health,
    internal_auth,
    me,
    packet,
    runs,
)
from priorauth.config import Settings, export_langsmith_env, get_settings
from priorauth.logs import configure_logging, log_context
from priorauth.tracing import app_version

PROTECTED = (
    cases,
    runs,
    approval,
    chat,
    documents,
    packet,
    feedback,
    evaluation,
    audit,
    admin_users,
    me,
)


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    # At server start, not at import: tests import this module and must never pick up
    # LANGSMITH_* from .env. LangSmith reads os.environ; only LANGSMITH_* keys are copied.
    export_langsmith_env()
    configure_logging(app.state.settings)
    yield
    runtime = app.state.runtime
    if runtime is not None and runtime.checkpointer is not None:
        from priorauth.agents.graph import close_checkpointer

        close_checkpointer(runtime.checkpointer)


async def bind_log_context(request: Request) -> AsyncIterator[None]:
    """Every log line written while a request is handled carries a request id and, on routes
    with {case_id} in the path, the case id (priorauth.logs)."""
    # async: set in the request's own context, which the route's worker thread copies (a sync
    # dependency would set it in a thread of its own, invisible to the route).
    with log_context(request_id=uuid4().hex[:12], case_id=request.path_params.get("case_id")):
        yield


def create_app(settings: Settings | None = None, runtime: Runtime | None = None) -> FastAPI:
    """settings: default get_settings(). runtime: the graph, storage and database to use;
    default built from settings on first use (tests pass their own)."""
    app = FastAPI(
        title="PriorAuth Intelligence API",
        version=app_version(),
        description="Administrative support only: prepares prior-authorization packets for "
        "human review. Does not diagnose, decide medical necessity, or submit to a payer.",
        lifespan=_lifespan,
    )
    app.state.settings = settings or get_settings()
    app.state.runtime = runtime
    app.state.health_db = None
    app.state.limiter = limiter
    install_error_handlers(app)
    app.include_router(health.router)
    logged = [Depends(bind_log_context), Depends(require_api_key)]
    app.include_router(internal_auth.router, dependencies=logged)
    for module in PROTECTED:
        app.include_router(module.router, dependencies=logged)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=app.state.settings.allowed_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST"],
        allow_headers=[
            "Content-Type",
            "X-API-Key",
            REVIEWER_HEADER,
            USER_ID_HEADER,
            SESSION_VERSION_HEADER,
            SESSION_ID_HEADER,
            CLIENT_IP_HEADER,
        ],
    )
    return app


app = create_app()
