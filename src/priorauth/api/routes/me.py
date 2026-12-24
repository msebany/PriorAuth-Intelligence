"""My account (Reviewer Accounts Guide ch. 10, ACC-13): every signed-in person, viewer included
(permission account:self), looks after their own account without an admin.

- Every route acts on current_user, the identity the Next.js server sends (X-User-Id, checked
  against the session version). No route takes a user id, and the bodies forbid unknown fields,
  so nobody can name another person's account here.
- Only the display name can be changed. Username, role and email are an admin's (rejected in
  ch. 10: usernames are evidence, roles an admin's decision).
- Change password: a wrong current password counts towards the lockout like a failed sign-in,
  and a locked account is refused even with the right one, so a stolen session cannot be used
  to guess the password. Success raises session_version: every session ends, this one too, and
  the person signs in again (simpler and safer than updating the current token).
- Sign out everywhere: session_version + 1 (and every session row marked ended).
- Sessions (ACC-19, SHOULD): GET /me/sessions lists my sign-ins, newest first, marking the one
  making the request; POST /me/sessions/{sid}/revoke ends one of MINE (another user's or an
  unknown sid: 404 session_not_found, the same answer, so ids cannot be probed). That device
  is refused at its next API call (current_user checks X-Session-Id) and at its next re-check.
- A caller without an account id (never since ACC-17 removed the demo sign-in): 409
  account_unavailable, kept as a guard.
- POST routes are rate limited per person (limits.ME). Nothing here logs a password.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, BackgroundTasks, Depends, Request, Response
from sqlalchemy import select, update

from priorauth.accounts.audit import record
from priorauth.accounts.passwords import check_password, hash_password, verify_password
from priorauth.api import limits
from priorauth.api.deps import CurrentUser, _session_ended, accounts_db, require, settings_dep
from priorauth.api.errors import ApiError
from priorauth.api.limits import limiter
from priorauth.api.models import (
    Me,
    PasswordChangeRequest,
    ProfileRequest,
    UserSession,
    UserSessionList,
)
from priorauth.api.routes import internal_auth
from priorauth.api.routes.internal_auth import WEAK_PASSWORD, wrong_password
from priorauth.config import Settings
from priorauth.storage.accounts import (
    audit_events,
    get_user,
    list_sessions,
    revoke_all_sessions,
    revoke_session,
    session_is_open,
    update_user,
    users,
)
from priorauth.storage.db import Database

router = APIRouter(prefix="/me", tags=["me"])

ERRORS: dict[int | str, dict[str, Any]] = {409: {}, 429: {}, 503: {}}


def _signed_in(user: Annotated[CurrentUser, Depends(require("account:self"))]) -> CurrentUser:
    """The caller, when there is an account behind the session (always, since ACC-17)."""
    if user.id is None:
        raise ApiError(
            409,
            "account_unavailable",
            "My account needs a signed-in user account.",
        )
    return user


Self = Annotated[CurrentUser, Depends(_signed_in)]


def _db(request: Request) -> Database:
    db = accounts_db(request)
    if db is None:
        raise ApiError(503, "database_not_configured", "DATABASE_URL is not set.")
    return db


def _row(conn: Any, user_id: str) -> dict:
    row = get_user(conn, user_id)
    if row is None or row["status"] != "active":  # changed since current_user read it
        raise _session_ended()
    return row


def _me(conn: Any, row: dict) -> Me:
    ip = conn.execute(
        select(audit_events.c.ip)
        .where(
            audit_events.c.action == "auth.login_succeeded",
            audit_events.c.target_id == row["id"],
        )
        .order_by(audit_events.c.id.desc())
        .limit(1)
    ).scalar_one_or_none()
    return Me(
        id=row["id"],
        username=row["username"],
        display_name=row["display_name"],
        email=row["email"],
        role=row["role"],
        last_login_at=row["last_login_at"],
        last_login_ip=ip,
        password_changed_at=row["password_changed_at"],
    )


def _audit(conn: Any, row: dict, action: str, request: Request, **details: Any) -> None:
    record(conn, row, action, "user", row["id"], row["username"], "success", request, **details)


@router.get("", response_model=Me, responses=ERRORS)
def get_me(request: Request, user: Self) -> Me:
    with _db(request).engine.connect() as conn:
        return _me(conn, _row(conn, user.id))


@router.post("/profile", response_model=Me, responses={**ERRORS, 422: {}})
@limiter.limit(limits.ME)
def update_profile(request: Request, body: ProfileRequest, user: Self) -> Me:
    with _db(request).engine.begin() as conn:
        row = _row(conn, user.id)
        update_user(conn, row["id"], display_name=body.display_name)
        _audit(conn, row, "user.profile_updated", request, fields=["display_name"])
        return _me(conn, _row(conn, row["id"]))


def _change_password(
    db: Database, settings: Settings, request: Request, user_id: str, body: PasswordChangeRequest
) -> dict:
    """Check the current password, set the new one, end every session. Returns the fresh row
    (for the "password changed" email). Runs in a worker thread (hashing is slow)."""
    with db.engine.connect() as conn:
        row = _row(conn, user_id)
    ok, _ = verify_password(row["password_hash"], body.current_password)  # always one check
    now = internal_auth._now()
    locked = row["locked_until"] is not None and row["locked_until"] > now
    if locked:
        raise internal_auth._invalid()
    if not ok:
        wrong_password(db, settings, row, now, request, reason="wrong_current_password")
        raise internal_auth._invalid()
    reason = check_password(
        body.new_password, row["username"], row["display_name"], settings=settings
    )
    if reason is not None:
        raise ApiError(422, "weak_password", WEAK_PASSWORD[reason], reason)
    new_hash = hash_password(body.new_password)  # slow: outside the transaction
    now = internal_auth._now()
    with db.engine.begin() as conn:
        changed = conn.execute(
            update(users)
            .where(
                users.c.id == row["id"],
                users.c.status == "active",
                users.c.password_hash == row["password_hash"],  # nobody changed it meanwhile
            )
            .values(
                password_hash=new_hash,
                password_changed_at=now,
                session_version=users.c.session_version + 1,  # every device signed out
                failed_attempts=0,
                locked_until=None,
                updated_at=now,
            )
        )
        if changed.rowcount != 1:
            raise internal_auth._invalid()
        _audit(conn, row, "auth.password_changed", request)
    return {**row, "password_changed_at": now}


@router.post(
    "/password",
    status_code=204,
    summary="Change my password; every session ends, this one too",
    responses={
        **ERRORS,
        401: {"description": "invalid_credentials (counts towards the lockout)"},
        422: {"description": "weak_password, with the failed rule in error.reason"},
    },
)
@limiter.limit(limits.ME)
async def change_password(
    request: Request,
    body: PasswordChangeRequest,
    user: Self,
    background: BackgroundTasks,
    settings: Annotated[Settings, Depends(settings_dep)],
) -> Response:
    db = _db(request)
    row = await asyncio.to_thread(_change_password, db, settings, request, user.id, body)
    background.add_task(internal_auth._send_password_changed, settings, row)
    return Response(status_code=204)  # FastAPI attaches the background task


@router.post(
    "/sign-out-everywhere",
    status_code=204,
    summary="End every session of mine, this one too",
    responses=ERRORS,
)
@limiter.limit(limits.ME)
def sign_out_everywhere(request: Request, user: Self) -> Response:
    with _db(request).engine.begin() as conn:
        row = _row(conn, user.id)
        conn.execute(
            update(users)
            .where(users.c.id == row["id"])
            .values(session_version=users.c.session_version + 1, updated_at=internal_auth._now())
        )
        revoke_all_sessions(conn, row["id"], internal_auth._now())
        _audit(conn, row, "auth.session_revoked", request, reason="self")
    return Response(status_code=204)


# --- sessions (ACC-19) ----------------------------------------------------------------------

# Match the frontend's Auth.js limits: the cookie lives 8 h after its last use, and a session
# ends 12 h after sign-in whatever the activity (AUTH_MAX_SESSION_HOURS default).
SESSION_IDLE_HOURS = 8
SESSION_MAX_HOURS = 12


def _session_status(session: dict, user: dict, now: datetime) -> str:
    if not session_is_open(session, user):
        return "ended"
    if session["last_seen_at"] < now - timedelta(hours=SESSION_IDLE_HOURS) or session[
        "created_at"
    ] < now - timedelta(hours=SESSION_MAX_HOURS):
        return "expired"
    return "active"


@router.get(
    "/sessions",
    response_model=UserSessionList,
    summary="My signed-in sessions, newest first",
    responses=ERRORS,
)
def get_sessions(request: Request, user: Self) -> UserSessionList:
    now = internal_auth._now()
    with _db(request).engine.connect() as conn:
        row = _row(conn, user.id)
        sessions = list_sessions(conn, row["id"])
    return UserSessionList(
        items=[
            UserSession(
                id=s["id"],
                created_at=s["created_at"],
                last_seen_at=s["last_seen_at"],
                ip=s["ip"],
                user_agent=s["user_agent"],
                status=_session_status(s, row, now),
                current=s["id"] == user.session_id,
            )
            for s in sessions
        ]
    )


@router.post(
    "/sessions/{session_id}/revoke",
    status_code=204,
    summary="Sign out one of my sessions",
    responses={**ERRORS, 404: {"description": "session_not_found (not mine, or unknown)"}},
)
@limiter.limit(limits.ME)
def revoke_my_session(request: Request, session_id: str, user: Self) -> Response:
    with _db(request).engine.begin() as conn:
        row = _row(conn, user.id)
        mine = {s["id"]: s for s in list_sessions(conn, row["id"])}
        if session_id not in mine:
            raise ApiError(404, "session_not_found", "No such session on your account.")
        if revoke_session(conn, row["id"], session_id, internal_auth._now()):
            _audit(conn, row, "auth.session_revoked", request, reason="one")
    return Response(status_code=204)
