"""Sign-in endpoints for the Next.js server (Reviewer Accounts Guide ch. 2 and 7).

Server to server only: X-API-Key is required (main.py), the browser proxy refuses the
"internal" path segment, and nobody is signed in yet, so there is no current_user and no
require() (the route inventory test exempts /internal/*).

POST /internal/auth/login. Rules that keep it safe:
- No user enumeration: unknown username, wrong password, invited, disabled, deleted and
  locked all get the SAME 401 body, byte for byte.
- Same time for every failure: exactly one password check per attempt, against the stored
  hash or (no usable hash) a dummy one; a locked account is still checked. Hashing runs in
  a worker thread (asyncio.to_thread), never on the event loop.
- Lockout: lockout_threshold wrong passwords in a row lock the account for lockout_minutes
  (auth.locked). The first attempt after a lock runs out starts a fresh count; otherwise one
  more wrong password would lock it again at once. A correct password while locked fails.
- Rate limit per address (X-Client-IP): slows guessing across many usernames, which the
  per-account lockout cannot. In memory per instance; the lockout is exact (database).
- Audit: auth.login_succeeded, auth.login_failed {reason}, auth.locked {minutes}. A failure
  names the target only when the account exists; a typed unknown username is never stored
  or logged. Nothing here logs a password, a hash or a username.
- A correct password with a legacy bcrypt (or outdated Argon2) hash is re-hashed to
  Argon2id ("rehash on login").

POST /internal/auth/session: Auth.js re-checks a session every 5 minutes (decision D8).

Signed-in sessions (ACC-19, guide ch. 10): a successful login inserts a user_sessions row in
the same transaction and returns its id (session_id, the token's sid claim); rows last seen
more than SESSION_RETENTION_DAYS ago are deleted then. The browser's address and user agent
come from X-Client-IP and X-Client-User-Agent (set by the Next.js server; the request's own
User-Agent is Node's). The re-check refuses a sid that is unknown, another user's, revoked,
or from before a session_version bump, and records last_seen_at. A token from before ACC-19
has no sid: it is checked by session version alone until it expires (12 h at most).

POST /internal/auth/invite/check and /invite/accept (ACC-11, guide ch. 6): the /invite page
reads the token from the link's fragment and sends it here in a body, never in a URL.
- One answer (400 invalid_token) for a token that is unknown, used, expired, of another
  purpose, or whose user is no longer invited: the page gives no hint which.
- A weak password is 422 weak_password with the rule that failed (reason); nothing is
  changed, so the same link still works.
- Accept marks the token used and activates the user in ONE transaction, each update
  guarded by its old state (unused, invited), so of two parallel accepts only one wins.
- It never signs the person in: they go to the sign-in page with their new password.
- The token is never logged or stored; only its SHA-256 is looked up.

POST /internal/auth/password/forgot, /password/reset/check and /password/reset (ACC-12, guide
ch. 7):
- Forgot always answers 202 with the same body. The lookup, the new token (older reset links
  deleted) and the email run in a BackgroundTask after the response, so unknown, no-email,
  disabled and valid accounts also take the same time. Limits: FORGOT per address (slowapi)
  and FORGOT_PER_ACCOUNT_PER_HOUR per account (counted in the audit log); over the account
  limit nothing is sent, and the answer is still the same.
- Reset check and reset work like invite check and accept, for a "reset" token of an ACTIVE
  user (a disabled or deleted account cannot reset). Reset also raises session_version
  (every device signed out), clears the lockout and sends the "password changed" email.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, BackgroundTasks, Depends, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select, update

from priorauth.accounts.audit import record
from priorauth.accounts.passwords import (
    MAX_LENGTH,
    Reason,
    check_password,
    hash_password,
    verify_password,
)
from priorauth.accounts.tokens import hash_token, new_token
from priorauth.api import limits
from priorauth.api.deps import _session_ended, accounts_db, settings_dep
from priorauth.api.errors import ApiError
from priorauth.api.limits import client_ip_key, limiter
from priorauth.config import Settings
from priorauth.email import password_changed_email, reset_email
from priorauth.service.admin_users import account_link, send_quietly
from priorauth.storage.accounts import (
    add_token,
    audit_events,
    auth_tokens,
    create_session,
    delete_sessions_before,
    delete_tokens,
    find_token_by_hash,
    get_session,
    get_user,
    get_user_by_email,
    get_user_by_username,
    session_is_open,
    touch_session,
    users,
    utcnow,
)
from priorauth.storage.db import Database

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/internal/auth", tags=["internal-auth"])

INVALID_CREDENTIALS = (
    "Username or password is incorrect, or the account is locked for a while. "
    "Try again later or reset your password."
)


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=MAX_LENGTH)


class LoginResponse(BaseModel):
    id: str
    username: str
    display_name: str
    role: str
    session_version: int
    session_id: str = Field(description="The new user_sessions row (the token's sid)")


class SessionRequest(BaseModel):
    user_id: str = Field(min_length=1, max_length=32)
    session_version: int = Field(ge=1)
    session_id: str | None = Field(default=None, max_length=64)


class SessionResponse(BaseModel):
    role: str
    display_name: str
    username: str


# A real token is 43 characters; anything else simply matches no row (same invalid_token).
TOKEN_MAX = 256


class InviteCheckRequest(BaseModel):
    token: str = Field(max_length=TOKEN_MAX)


class InviteCheckResponse(BaseModel):
    username: str
    display_name: str


class InviteAcceptRequest(BaseModel):
    token: str = Field(max_length=TOKEN_MAX)
    # Room above MAX_LENGTH so an over-long password gets weak_password/too_long, not a
    # validation error; the cap still keeps a 1 MB "password" from reaching the hasher.
    password: str = Field(min_length=1, max_length=4 * MAX_LENGTH)


INVALID_TOKEN = "This invite link is not valid any more. Ask your administrator for a new invite."

WEAK_PASSWORD: dict[Reason, str] = {
    "too_short": "Use a longer password. A few unrelated words work well.",
    "too_long": f"Use at most {MAX_LENGTH} characters.",
    "contains_username": "The password must not contain your username.",
    "contains_name": "The password must not contain your name.",
    "common": "This password is too common. Choose a less predictable one.",
    "breached": "This password appears in known data breaches. Choose another one.",
}


CLIENT_USER_AGENT_HEADER = "X-Client-User-Agent"  # the browser's, sent by the Next.js server
SESSION_RETENTION_DAYS = 30


def _client_info(request: Request) -> tuple[str | None, str | None]:
    """The browser's address and user agent, as the Next.js server reports them."""
    ip = (request.headers.get("X-Client-IP") or "").strip() or None
    agent = (request.headers.get(CLIENT_USER_AGENT_HEADER) or "").strip() or None
    return ip, agent


def _now() -> datetime:
    """The clock (tests patch it to move past a lock)."""
    return utcnow()


def _db(request: Request) -> Database:
    db = accounts_db(request)
    if db is None:
        raise ApiError(503, "database_not_configured", "DATABASE_URL is not set.")
    return db


def _invalid() -> ApiError:
    return ApiError(401, "invalid_credentials", INVALID_CREDENTIALS)


def _invalid_token() -> ApiError:
    return ApiError(400, "invalid_token", INVALID_TOKEN)


def _failed(
    db: Database, user: dict | None, reason: str, request: Request, conn: Any = None
) -> None:
    target = ("user", user["id"], user["username"]) if user else (None, None, None)
    record(conn or db, None, "auth.login_failed", *target, "failure", request, reason=reason)


def wrong_password(
    db: Database,
    settings: Settings,
    user: dict,
    now: datetime,
    request: Request,
    reason: str = "wrong_password",
) -> None:
    """Count a wrong password (atomic +1), lock at the threshold, audit, one transaction.
    Also used by POST /me/password (reason wrong_current_password): a stolen session must
    not become a way round the lockout."""
    lock_expired = user["locked_until"] is not None and user["locked_until"] <= now
    attempts = 1 if lock_expired else users.c.failed_attempts + 1
    with db.engine.begin() as conn:
        conn.execute(
            update(users)
            .where(users.c.id == user["id"])
            .values(failed_attempts=attempts, locked_until=None, updated_at=now)
        )
        count = conn.execute(
            select(users.c.failed_attempts).where(users.c.id == user["id"])
        ).scalar_one()
        _failed(db, user, reason, request, conn)
        if count >= settings.lockout_threshold:
            conn.execute(
                update(users)
                .where(users.c.id == user["id"])
                .values(
                    locked_until=now + timedelta(minutes=settings.lockout_minutes),
                    updated_at=now,
                )
            )
            record(
                conn,
                None,
                "auth.locked",
                "user",
                user["id"],
                user["username"],
                "success",
                request,
                minutes=settings.lockout_minutes,
            )


def _succeeded(
    db: Database, user: dict, password: str, needs_rehash: bool, now: datetime, request: Request
) -> dict | None:
    """Record the sign-in and open a session row, or None when the account changed since it
    was read (disabled, locked by a parallel attempt, or a new password): then it is a failure
    like any other. The returned row carries the new session's id as "session_id"."""
    new_hash = hash_password(password) if needs_rehash else None  # slow: outside the transaction
    values: dict[str, Any] = dict(
        failed_attempts=0, locked_until=None, last_login_at=now, updated_at=now
    )
    if new_hash is not None:
        values["password_hash"] = new_hash
    with db.engine.begin() as conn:
        changed = conn.execute(
            update(users)
            .where(
                users.c.id == user["id"],
                users.c.status == "active",
                users.c.password_hash == user["password_hash"],
                or_(users.c.locked_until.is_(None), users.c.locked_until <= now),
            )
            .values(**values)
        )
        if changed.rowcount != 1:
            _failed(db, user, "account_changed", request, conn)
            return None
        record(
            conn,
            user,
            "auth.login_succeeded",
            "user",
            user["id"],
            user["username"],
            "success",
            request,
        )
        fresh = get_user(conn, user["id"])
        assert fresh is not None
        ip, agent = _client_info(request)
        delete_sessions_before(conn, now - timedelta(days=SESSION_RETENTION_DAYS))
        session_id = create_session(
            conn,
            user_id=fresh["id"],
            session_version=fresh["session_version"],
            ip=ip,
            user_agent=agent,
            now=now,
        )
    return {**fresh, "session_id": session_id}


def _login(
    db: Database, settings: Settings, request: Request, username: str, password: str
) -> dict | None:
    """The signed-in user's row, or None for every kind of failure. Runs in a worker thread."""
    with db.engine.connect() as conn:
        user = get_user_by_username(conn, username.strip())
    # Exactly one check per attempt, whatever happens next (no usable hash: a dummy one).
    ok, needs_rehash = verify_password(user["password_hash"] if user else None, password)
    now = _now()
    if user is None:
        _failed(db, None, "unknown_user", request)
        return None
    if user["status"] != "active":
        _failed(db, user, "not_active", request)
        return None
    if user["locked_until"] is not None and user["locked_until"] > now:
        _failed(db, user, "locked", request)
        return None
    if not ok:
        wrong_password(db, settings, user, now, request)
        return None
    return _succeeded(db, user, password, needs_rehash, now, request)


@router.post(
    "/login",
    response_model=LoginResponse,
    summary="Check a username and password (Next.js server only)",
    responses={401: {"description": "invalid_credentials, the same body for every failure"}},
)
@limiter.limit(limits.LOGIN, key_func=client_ip_key)
async def login(
    request: Request,
    body: LoginRequest,
    settings: Annotated[Settings, Depends(settings_dep)],
) -> LoginResponse:
    db = _db(request)
    user = await asyncio.to_thread(_login, db, settings, request, body.username, body.password)
    if user is None:
        raise _invalid()
    return LoginResponse(
        id=user["id"],
        username=user["username"],
        display_name=user["display_name"],
        role=user["role"],
        session_version=user["session_version"],
        session_id=user["session_id"],
    )


@router.post(
    "/session",
    response_model=SessionResponse,
    summary="Re-check a signed-in session (Next.js server only)",
    responses={401: {"description": "session_revoked"}},
)
def check_session(request: Request, body: SessionRequest) -> SessionResponse:
    db = _db(request)
    with db.engine.begin() as conn:
        user = get_user(conn, body.user_id)
        if (
            user is None
            or user["status"] != "active"
            or user["session_version"] != body.session_version
        ):
            raise _session_ended()  # the same body as an ended session on any API call
        if body.session_id is not None:
            row = get_session(conn, body.session_id)
            if not session_is_open(row, user):
                raise _session_ended()
            touch_session(conn, body.session_id, _now())
    return SessionResponse(
        role=user["role"], display_name=user["display_name"], username=user["username"]
    )


def _find_token(
    conn: Any, token: str, now: datetime, purpose: str, status: str, invalid: ApiError
) -> tuple[dict, dict]:
    """The token row and its user, or `invalid` for every kind of failure: unknown, used,
    expired, another purpose, or a user who is not (any more) in `status`."""
    row = find_token_by_hash(conn, hash_token(token)) if token else None
    if (
        row is None
        or row["purpose"] != purpose
        or row["used_at"] is not None
        or row["expires_at"] <= now
    ):
        raise invalid
    user = get_user(conn, row["user_id"])
    if user is None or user["status"] != status:
        raise invalid
    return row, user


def _find_invite(conn: Any, token: str, now: datetime) -> tuple[dict, dict]:
    """The invite token row and its (still invited) user, or invalid_token."""
    return _find_token(conn, token, now, "invite", "invited", _invalid_token())


def _accept_invite(
    db: Database, settings: Settings, request: Request, token: str, password: str
) -> None:
    """Set the password and activate the user. Runs in a worker thread (hashing is slow)."""
    with db.engine.connect() as conn:
        row, user = _find_invite(conn, token, _now())
    reason = check_password(password, user["username"], user["display_name"], settings=settings)
    if reason is not None:
        raise ApiError(422, "weak_password", WEAK_PASSWORD[reason], reason)
    new_hash = hash_password(password)  # slow: outside the transaction
    now = _now()
    with db.engine.begin() as conn:  # an ApiError raised inside rolls everything back
        used = conn.execute(
            update(auth_tokens)
            .where(
                auth_tokens.c.id == row["id"],
                auth_tokens.c.used_at.is_(None),
                auth_tokens.c.expires_at > now,
            )
            .values(used_at=now)
        )
        if used.rowcount != 1:  # a parallel accept won, or the link ran out meanwhile
            raise _invalid_token()
        activated = conn.execute(
            update(users)
            .where(users.c.id == user["id"], users.c.status == "invited")
            .values(
                password_hash=new_hash,
                status="active",
                password_changed_at=now,
                failed_attempts=0,
                locked_until=None,
                updated_at=now,
            )
        )
        if activated.rowcount != 1:  # deleted or changed by an admin meanwhile
            raise _invalid_token()
        record(
            conn,
            user,
            "user.invite_accepted",
            "user",
            user["id"],
            user["username"],
            "success",
            request,
        )


@router.post(
    "/invite/check",
    response_model=InviteCheckResponse,
    summary="Check an invite link before showing the set-password form (Next.js server only)",
    responses={400: {"description": "invalid_token, the same body for every failure"}},
)
@limiter.limit(limits.INVITE, key_func=client_ip_key)
def check_invite(request: Request, body: InviteCheckRequest) -> InviteCheckResponse:
    db = _db(request)
    with db.engine.connect() as conn:
        _, user = _find_invite(conn, body.token, _now())
    return InviteCheckResponse(username=user["username"], display_name=user["display_name"])


@router.post(
    "/invite/accept",
    status_code=204,
    summary="Set the password of an invited user and activate it (Next.js server only)",
    responses={
        400: {"description": "invalid_token, the same body for every failure"},
        422: {"description": "weak_password, with the failed rule in error.reason"},
    },
)
@limiter.limit(limits.INVITE, key_func=client_ip_key)
async def accept_invite(
    request: Request,
    body: InviteAcceptRequest,
    settings: Annotated[Settings, Depends(settings_dep)],
) -> Response:
    db = _db(request)
    await asyncio.to_thread(_accept_invite, db, settings, request, body.token, body.password)
    return Response(status_code=204)


# --- forgot and reset password (ACC-12, guide ch. 7) ------------------------------------


class ForgotRequest(BaseModel):
    username_or_email: str = Field(min_length=1, max_length=254)


class ForgotResponse(BaseModel):
    message: str


class ResetCheckRequest(BaseModel):
    token: str = Field(max_length=TOKEN_MAX)


class ResetCheckResponse(BaseModel):
    username: str
    display_name: str


class ResetRequest(BaseModel):
    token: str = Field(max_length=TOKEN_MAX)
    password: str = Field(min_length=1, max_length=4 * MAX_LENGTH)  # see InviteAcceptRequest


INVALID_RESET_TOKEN = (
    "This reset link is not valid any more. Ask for a new one on the Forgot password page."
)


def _forgot_message(settings: Settings) -> str:
    return (
        f"If an account matches, we sent a link. It works for {settings.reset_ttl_minutes} minutes."
    )


def _invalid_reset_token() -> ApiError:
    return ApiError(400, "invalid_token", INVALID_RESET_TOKEN)


def _find_reset(conn: Any, token: str, now: datetime) -> tuple[dict, dict]:
    """The reset token row and its (still active) user, or invalid_token: a disabled or
    deleted account cannot reset its password, whatever links it still holds."""
    return _find_token(conn, token, now, "reset", "active", _invalid_reset_token())


def _resets_in_last_hour(conn: Any, user_id: str, now: datetime) -> int:
    """Reset links this account got in the last hour (self-service and admin), from the
    audit log: exact across instances, and older tokens are deleted so cannot be counted."""
    return conn.execute(
        select(func.count())
        .select_from(audit_events)
        .where(
            audit_events.c.action == "auth.password_reset_requested",
            audit_events.c.target_id == user_id,
            audit_events.c.at >= now - timedelta(hours=1),
        )
    ).scalar_one()


def _find_account(conn: Any, username_or_email: str) -> dict | None:
    typed = username_or_email.strip()
    if "@" in typed:  # usernames cannot hold "@" (USERNAME_PATTERN)
        return get_user_by_email(conn, typed)
    return get_user_by_username(conn, typed)


def _send_reset_link(
    db: Database, settings: Settings, request: Request, username_or_email: str
) -> None:
    """The work behind forgot password, run after the response is sent (BackgroundTask), so
    every answer takes the same time. Only an active account with an email, under its hourly
    limit, gets a link. Never raises: a failure is logged by exception type only (never the
    typed name, the address or the link)."""
    try:
        token, token_hash = new_token()
        now = _now()
        expires = now + timedelta(minutes=settings.reset_ttl_minutes)
        with db.engine.begin() as conn:
            user = _find_account(conn, username_or_email)
            if user is None or user["status"] != "active" or not user["email"]:
                return
            if _resets_in_last_hour(conn, user["id"], now) >= limits.FORGOT_PER_ACCOUNT_PER_HOUR:
                return
            delete_tokens(conn, user["id"], "reset")
            add_token(
                conn,
                user_id=user["id"],
                purpose="reset",
                token_hash=token_hash,
                expires_at=expires,
            )
            record(
                conn,
                None,
                "auth.password_reset_requested",
                "user",
                user["id"],
                user["username"],
                "success",
                request,
                ttl_minutes=settings.reset_ttl_minutes,
            )
        url = account_link(settings, "reset-password", token)
        send_quietly(settings, user["email"], reset_email(user["display_name"], url, expires))
    except Exception as exc:  # noqa: BLE001  the person already has their answer
        logger.warning("forgot password failed: %s", type(exc).__name__)


def _reset_password(
    db: Database, settings: Settings, request: Request, token: str, password: str
) -> dict:
    """Set a new password from a reset link and end every session. Returns the user (for
    the "password changed" email). Runs in a worker thread (hashing is slow)."""
    with db.engine.connect() as conn:
        row, user = _find_reset(conn, token, _now())
    reason = check_password(password, user["username"], user["display_name"], settings=settings)
    if reason is not None:
        raise ApiError(422, "weak_password", WEAK_PASSWORD[reason], reason)
    new_hash = hash_password(password)  # slow: outside the transaction
    now = _now()
    with db.engine.begin() as conn:  # an ApiError raised inside rolls everything back
        used = conn.execute(
            update(auth_tokens)
            .where(
                auth_tokens.c.id == row["id"],
                auth_tokens.c.used_at.is_(None),
                auth_tokens.c.expires_at > now,
            )
            .values(used_at=now)
        )
        if used.rowcount != 1:  # a parallel reset won, or the link ran out meanwhile
            raise _invalid_reset_token()
        changed = conn.execute(
            update(users)
            .where(users.c.id == user["id"], users.c.status == "active")
            .values(
                password_hash=new_hash,
                password_changed_at=now,
                session_version=users.c.session_version + 1,  # every device signed out
                failed_attempts=0,
                locked_until=None,
                updated_at=now,
            )
        )
        if changed.rowcount != 1:  # disabled or deleted by an admin meanwhile
            raise _invalid_reset_token()
        record(
            conn,
            user,
            "auth.password_reset_completed",
            "user",
            user["id"],
            user["username"],
            "success",
            request,
        )
    return {**user, "password_changed_at": now}


def _send_password_changed(settings: Settings, user: dict) -> None:
    send_quietly(
        settings,
        user["email"],
        password_changed_email(user["display_name"], user["password_changed_at"]),
    )


@router.post(
    "/password/forgot",
    status_code=202,
    response_model=ForgotResponse,
    summary="Ask for a password reset link (Next.js server only)",
    responses={202: {"description": "The same answer whether or not an account matches"}},
)
@limiter.limit(limits.FORGOT, key_func=client_ip_key)
def forgot_password(
    request: Request,
    body: ForgotRequest,
    background: BackgroundTasks,
    settings: Annotated[Settings, Depends(settings_dep)],
) -> ForgotResponse:
    db = _db(request)
    background.add_task(_send_reset_link, db, settings, request, body.username_or_email)
    return ForgotResponse(message=_forgot_message(settings))


@router.post(
    "/password/reset/check",
    response_model=ResetCheckResponse,
    summary="Check a reset link before showing the new-password form (Next.js server only)",
    responses={400: {"description": "invalid_token, the same body for every failure"}},
)
@limiter.limit(limits.RESET, key_func=client_ip_key)
def check_reset(request: Request, body: ResetCheckRequest) -> ResetCheckResponse:
    db = _db(request)
    with db.engine.connect() as conn:
        _, user = _find_reset(conn, body.token, _now())
    return ResetCheckResponse(username=user["username"], display_name=user["display_name"])


@router.post(
    "/password/reset",
    status_code=204,
    summary="Set a new password from a reset link and end every session (Next.js server only)",
    responses={
        400: {"description": "invalid_token, the same body for every failure"},
        422: {"description": "weak_password, with the failed rule in error.reason"},
    },
)
@limiter.limit(limits.RESET, key_func=client_ip_key)
async def reset_password(
    request: Request,
    body: ResetRequest,
    background: BackgroundTasks,
    settings: Annotated[Settings, Depends(settings_dep)],
) -> Response:
    db = _db(request)
    user = await asyncio.to_thread(
        _reset_password, db, settings, request, body.token, body.password
    )
    background.add_task(_send_password_changed, settings, user)
    return Response(status_code=204)  # FastAPI attaches the background task
