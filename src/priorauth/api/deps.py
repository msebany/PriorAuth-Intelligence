"""FastAPI dependencies: settings, the API key, the reviewer, storage and the run runtime.

Why here: every route needs the same few things, and tests swap them in one place
(create_app(settings=..., runtime=...) or app.dependency_overrides).

- The API key (X-API-Key) is compared in constant time. Without BACKEND_API_KEY the API
  refuses every protected route (503): it never runs open by accident.
- The reviewer comes from the X-Reviewer header, which the Next.js proxy fills from the
  login session; never from a request body (guide ch. 13).
- Who the caller is and what they may do: current_user and require(permission) (Reviewer
  Accounts guide ch. 3). Every protected route has a require(); a test walks app.routes.
- Runtime holds the process's one compiled graph and its checkpointer, built on first use
  (make_checkpointer runs .setup() once), plus storage and the metadata database.
"""

from __future__ import annotations

import hmac
import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, Request
from fastapi.security import APIKeyHeader

from priorauth.accounts.audit import record
from priorauth.api.errors import ApiError
from priorauth.api.permissions import ALL_PERMISSIONS, allows
from priorauth.config import Settings, get_settings
from priorauth.service.cases import work_dir
from priorauth.service.uploads import BlobUrlFetcher, Fetcher
from priorauth.storage import Storage, get_storage, open_database
from priorauth.storage.accounts import get_session, get_user, session_is_open
from priorauth.storage.db import Database

API_KEY_HEADER = "X-API-Key"
REVIEWER_HEADER = "X-Reviewer"
USER_ID_HEADER = "X-User-Id"
SESSION_VERSION_HEADER = "X-Session-Version"
SESSION_ID_HEADER = "X-Session-Id"  # the token's sid (ACC-19); absent on pre-ACC-19 tokens
CLIENT_IP_HEADER = "X-Client-IP"
MAX_REVIEWER_LEN = 255

logger = logging.getLogger(__name__)

_api_key = APIKeyHeader(name=API_KEY_HEADER, auto_error=False, description="BACKEND_API_KEY")


def settings_dep(request: Request) -> Settings:
    return request.app.state.settings


def require_api_key(
    settings: Annotated[Settings, Depends(settings_dep)],
    key: Annotated[str | None, Depends(_api_key)],
) -> None:
    expected = settings.backend_api_key.get_secret_value() if settings.backend_api_key else ""
    if not expected:
        raise ApiError(503, "api_key_not_configured", "BACKEND_API_KEY is not set.")
    if not key:
        raise ApiError(401, "missing_api_key", f"The {API_KEY_HEADER} header is required.")
    if not hmac.compare_digest(key.encode(), expected.encode()):
        raise ApiError(401, "invalid_api_key", f"The {API_KEY_HEADER} header is not valid.")


@dataclass(frozen=True)
class CurrentUser:
    """Who is calling. id is None in demo mode (no users table yet)."""

    id: str | None
    username: str
    display_name: str
    role: str
    session_id: str | None = None


_accounts_db_lock = threading.Lock()


def accounts_db(request: Request) -> Database | None:
    """The database with the users table: the runtime's when it exists, else one opened once
    per app (like /health), so a read-only route never builds the graph for a user lookup."""
    state = request.app.state
    if state.runtime is not None:
        return state.runtime.db
    if getattr(state, "accounts_db", None) is None:
        with _accounts_db_lock:
            if getattr(state, "accounts_db", None) is None:
                state.accounts_db = open_database(state.settings)
    return state.accounts_db


def _session_ended() -> ApiError:
    return ApiError(401, "session_revoked", "Your session has ended. Please sign in again.")


def current_user(request: Request) -> CurrentUser:
    """The caller, from headers only the Next.js server sets (the API key proves that).

    X-User-Id and X-Session-Version must name an active user whose session version is
    unchanged (else 401 session_revoked), and X-Reviewer must be that user's username (else
    422). The role comes from the database, never from a header. There is no other way in:
    the X-Reviewer-only demo mode was removed in ACC-17.

    X-Session-Id (ACC-19), when sent, must name an open session of this user (theirs, not
    revoked, current session version): signing out one device ends it at its next API call
    (decision D8). A token from before ACC-19 sends none and is checked by version alone."""
    reviewer = (request.headers.get(REVIEWER_HEADER) or "").strip()
    user_id = (request.headers.get(USER_ID_HEADER) or "").strip()
    version = (request.headers.get(SESSION_VERSION_HEADER) or "").strip()
    if not user_id or not version.isdigit():
        raise _session_ended()
    db = accounts_db(request)
    if db is None:
        raise ApiError(503, "database_not_configured", "DATABASE_URL is not set.")
    session_id = (request.headers.get(SESSION_ID_HEADER) or "").strip() or None
    with db.engine.connect() as conn:
        row = get_user(conn, user_id)
        session = get_session(conn, session_id) if session_id else None
    if row is None or row["status"] != "active" or row["session_version"] != int(version):
        raise _session_ended()
    if session_id is not None and not session_is_open(session, row):
        raise _session_ended()
    if reviewer != row["username"]:
        raise ApiError(
            422,
            "reviewer_required",
            f"The {REVIEWER_HEADER} header must be the signed-in user's username.",
        )
    return CurrentUser(
        id=row["id"],
        username=row["username"],
        display_name=row["display_name"],
        role=row["role"],
        session_id=session_id,
    )


def _record_denied(request: Request, user: CurrentUser, permission: str) -> None:
    """Write access.denied; a failure is logged by type and never changes the response."""
    try:
        db = accounts_db(request)
        if db is None:
            return
        actor = user if user.id else (user.username or None)
        record(
            db,
            actor,
            "access.denied",
            None,
            None,
            None,
            "denied",
            request,
            permission=permission,
            method=request.method,
            path=request.url.path,
        )
    except Exception as exc:  # noqa: BLE001  the audit never breaks a request
        logger.warning("audit write failed: %s", type(exc).__name__)


def require(permission: str) -> Callable[..., CurrentUser]:
    """A dependency that returns the caller when their role has the permission, else 403
    forbidden (and an access.denied audit row). Put it on every protected route."""
    if permission not in ALL_PERMISSIONS:
        raise ValueError(f"unknown permission: {permission}")

    def dependency(
        request: Request, user: Annotated[CurrentUser, Depends(current_user)]
    ) -> CurrentUser:
        if allows(user.role, permission):
            return user
        _record_denied(request, user, permission)
        raise ApiError(403, "forbidden", "Your role does not allow this.")

    dependency.permission = permission  # type: ignore[attr-defined]  (route inventory test)
    dependency.__name__ = "require_" + permission.replace(":", "_")
    return dependency


def reviewer_dep(request: Request) -> str:
    reviewer = (request.headers.get(REVIEWER_HEADER) or "").strip()
    if not reviewer or len(reviewer) > MAX_REVIEWER_LEN:
        raise ApiError(
            422,
            "reviewer_required",
            f"The {REVIEWER_HEADER} header (the signed-in reviewer) is required.",
        )
    return reviewer


def storage_dep() -> Storage:
    return get_storage()


def fetcher_dep() -> Fetcher:
    return BlobUrlFetcher(get_settings().blob_read_write_token)


# ---------------------------------------------------------------------------
# The run runtime
# ---------------------------------------------------------------------------


@dataclass
class Runtime:
    graph: Any
    storage: Storage
    db: Database
    work_dir: Path
    checkpointer: Any = None


def build_runtime(settings: Settings) -> Runtime:
    """The production runtime: configured storage, DATABASE_URL, the persistent saver."""
    from priorauth.agents.graph import build_graph, make_checkpointer

    db = open_database(settings)
    if db is None:
        raise ApiError(503, "database_not_configured", "DATABASE_URL is not set.")
    storage = get_storage(settings)
    checkpointer = make_checkpointer()
    graph = build_graph(checkpointer=checkpointer, storage=storage, db=db)
    return Runtime(graph, storage, db, work_dir(settings.cache_dir), checkpointer)


_build_lock = threading.Lock()


def runtime_dep(request: Request) -> Runtime:
    state = request.app.state
    if state.runtime is None:
        with _build_lock:
            if state.runtime is None:
                state.runtime = build_runtime(state.settings)
    return state.runtime


def case_row_dep(case_id: str, runtime: Annotated[Runtime, Depends(runtime_dep)]) -> dict:
    """The case's database row; 404 for an unknown (or malformed) case id."""
    row = runtime.db.get_case(case_id)
    if row is None:
        raise ApiError(404, "case_not_found", "No case with this id.")
    return row
