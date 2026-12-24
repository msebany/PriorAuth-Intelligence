"""Account tables: users, auth_tokens (invites and password resets) and audit_events.

Why here: FastAPI owns every table (Reviewer Accounts Guide ch. 2), so the frontend never
needs database credentials. The tables sit on storage.db's `metadata`, so the existing
create_all() adds them on the next start; we only add tables and never change existing ones
(decision D5), so no migration tool is needed yet.

Why functions that take a Connection, not Database methods: an admin change and its audit
row must be saved in ONE transaction (ch. 4 and 9). Database methods each open their own
transaction; these functions run inside the caller's, e.g.

    with db.engine.begin() as conn:
        update_user(conn, user_id, role="viewer", session_version=v + 1)
        add_audit_event(conn, action="user.role_changed", outcome="success", ...)

Rules kept by this module:
- Every time is UTC and comes back timezone-aware, on SQLite too (UTCDateTime).
- A username is never changed and never reused, even after a (soft) delete: approvals keep
  pointing to it. Usernames and emails are unique in any letter case.
- Only a token's SHA-256 is stored, never the token itself.
- audit_events is append-only: there is an add and a list function and nothing else.
- Password hashes and token hashes are data for the caller; nothing here logs them.
"""

from __future__ import annotations

import re
import secrets
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Table,
    Text,
    and_,
    func,
    insert,
    or_,
    select,
    update,
)
from sqlalchemy.engine import Connection, Dialect
from sqlalchemy.types import TypeDecorator

from priorauth.storage.db import metadata

ROLES = ("admin", "reviewer", "viewer")
STATUSES = ("invited", "active", "disabled", "deleted")
TOKEN_PURPOSES = ("invite", "reset")
AUDIT_OUTCOMES = ("success", "failure", "denied")
AUDIT_TARGET_TYPES = ("user", "case", "system")

USERNAME_RE = re.compile(r"[A-Za-z0-9._-]{1,64}")  # same rule as DEMO_USERS today
TOKEN_HASH_RE = re.compile(r"[0-9a-f]{64}")

# Fields update_user may change. Never id, username or created_*: approvals and the audit
# log point to them.
UPDATABLE_USER_FIELDS = frozenset(
    {
        "display_name",
        "email",
        "password_hash",
        "role",
        "status",
        "session_version",
        "failed_attempts",
        "locked_until",
        "last_login_at",
        "password_changed_at",
        "deleted_at",
        "deleted_by",
    }
)


def utcnow() -> datetime:
    return datetime.now(UTC)


class UTCDateTime(TypeDecorator):
    """DateTime(timezone=True) that always stores UTC and always returns an aware UTC time.

    SQLite keeps no time zone, so a plain DateTime(timezone=True) reads back naive there.
    Naive input is refused: it would be ambiguous."""

    impl = DateTime
    cache_ok = True

    def __init__(self) -> None:
        super().__init__(timezone=True)

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("naive datetime: pass a timezone-aware (UTC) time")
        value = value.astimezone(UTC)
        return value if dialect.name == "postgresql" else value.replace(tzinfo=None)

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)


users = Table(
    "users",
    metadata,
    Column("id", String(32), primary_key=True),  # "usr_" + 24 random hex: not guessable
    Column("username", String(64), nullable=False),
    Column("display_name", String(100), nullable=False),
    Column("email", String(254), nullable=True),  # empty for imported demo users
    Column("password_hash", Text, nullable=True),  # empty while invited and after delete
    Column("role", String(16), nullable=False),
    Column("status", String(16), nullable=False),
    Column("session_version", Integer, nullable=False, default=1),
    Column("failed_attempts", Integer, nullable=False, default=0),
    Column("locked_until", UTCDateTime(), nullable=True),
    Column("last_login_at", UTCDateTime(), nullable=True),
    Column("password_changed_at", UTCDateTime(), nullable=True),
    Column("created_at", UTCDateTime(), nullable=False),
    Column("updated_at", UTCDateTime(), nullable=False),
    Column("created_by", String(32), nullable=True),  # admin's user id; empty for the CLI
    Column("deleted_at", UTCDateTime(), nullable=True),
    Column("deleted_by", String(32), nullable=True),
)
Index("uq_users_username_lower", func.lower(users.c.username), unique=True)
Index("uq_users_email_lower", func.lower(users.c.email), unique=True)  # NULLs may repeat

auth_tokens = Table(
    "auth_tokens",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("user_id", String(32), ForeignKey("users.id"), nullable=False, index=True),
    Column("purpose", String(16), nullable=False),
    Column("token_hash", String(64), nullable=False, unique=True),  # SHA-256 of the token
    Column("created_at", UTCDateTime(), nullable=False),
    Column("expires_at", UTCDateTime(), nullable=False),
    Column("used_at", UTCDateTime(), nullable=True),
    Column("created_by", String(32), nullable=True),  # empty for "forgot password"
)

audit_events = Table(
    "audit_events",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),  # order of writing
    Column("at", UTCDateTime(), nullable=False, index=True),
    Column("actor_id", String(32), nullable=True),
    Column("actor_username", String(64), nullable=True),  # copied at write time
    Column("action", String(64), nullable=False, index=True),
    Column("target_type", String(16), nullable=True),
    Column("target_id", String(64), nullable=True),
    Column("target_label", String(100), nullable=True),
    Column("outcome", String(16), nullable=False),
    Column("ip", String(45), nullable=True),
    Column("user_agent", String(200), nullable=True),
    Column("details", JSON, nullable=False),
)

# Signed-in sessions (ACC-19, guide ch. 10): one row per sign-in, so a person can see their
# devices and end one. The id is the token's `sid` claim, random and never the JWT itself.
# session_version is copied at sign-in: a later bump (sign out everywhere, password change,
# disable, role change) ends the row too, without touching it.
user_sessions = Table(
    "user_sessions",
    metadata,
    Column("id", String(40), primary_key=True),  # "ses_" + 32 random hex
    Column("user_id", String(32), ForeignKey("users.id"), nullable=False, index=True),
    Column("session_version", Integer, nullable=False),
    Column("created_at", UTCDateTime(), nullable=False),
    Column("last_seen_at", UTCDateTime(), nullable=False),
    Column("ip", String(45), nullable=True),
    Column("user_agent", String(200), nullable=True),
    Column("revoked_at", UTCDateTime(), nullable=True),
)

USER_SORT_COLUMNS = {
    "username": func.lower(users.c.username),
    "name": func.lower(users.c.display_name),
    "role": users.c.role,
    "status": users.c.status,
    "created": users.c.created_at,
    "last_login": users.c.last_login_at,
}


def _rows(conn: Connection, query) -> list[dict[str, Any]]:
    return [dict(r._mapping) for r in conn.execute(query)]


def _one(conn: Connection, query) -> dict[str, Any] | None:
    rows = _rows(conn, query.limit(1))
    return rows[0] if rows else None


def _check_choice(value: str, choices: tuple[str, ...], what: str) -> None:
    if value not in choices:
        raise ValueError(f"unknown {what}")  # never echo the value


def _clean_email(email: str | None) -> str | None:
    email = (email or "").strip()
    if len(email) > 254:
        raise ValueError("email too long")
    return email or None  # "" would collide in the unique index; NULLs do not


def _clean_display_name(name: str) -> str:
    name = name.strip()
    if not 1 <= len(name) <= 100:
        raise ValueError("display name must be 1-100 characters")
    return name


def new_user_id() -> str:
    return "usr_" + secrets.token_hex(12)


# --- users ------------------------------------------------------------------------------


def create_user(
    conn: Connection,
    *,
    username: str,
    display_name: str,
    role: str,
    status: str = "invited",
    email: str | None = None,
    password_hash: str | None = None,
    created_by: str | None = None,
) -> dict[str, Any]:
    """Insert a user and return the row. A username or email that exists in any letter case
    (including a deleted user's username) raises sqlalchemy.exc.IntegrityError."""
    if not USERNAME_RE.fullmatch(username):
        raise ValueError("username: 1-64 letters, digits, '.', '_' or '-'")
    _check_choice(role, ROLES, "role")
    _check_choice(status, STATUSES, "status")
    now = utcnow()
    user_id = new_user_id()
    conn.execute(
        insert(users).values(
            id=user_id,
            username=username,
            display_name=_clean_display_name(display_name),
            email=_clean_email(email),
            password_hash=password_hash,
            role=role,
            status=status,
            session_version=1,
            failed_attempts=0,
            created_at=now,
            updated_at=now,
            created_by=created_by,
        )
    )
    user = get_user(conn, user_id)
    assert user is not None
    return user


def get_user(conn: Connection, user_id: str) -> dict[str, Any] | None:
    return _one(conn, select(users).where(users.c.id == user_id))


def get_user_by_username(conn: Connection, username: str) -> dict[str, Any] | None:
    """Case-insensitive: "Reviewer1" finds "reviewer1"."""
    return _one(conn, select(users).where(func.lower(users.c.username) == func.lower(username)))


def get_user_by_email(conn: Connection, email: str) -> dict[str, Any] | None:
    email = (email or "").strip()
    if not email:
        return None
    return _one(conn, select(users).where(func.lower(users.c.email) == func.lower(email)))


def list_users(
    conn: Connection,
    *,
    q: str | None = None,
    role: str | None = None,
    status: str | Iterable[str] | None = None,
    sort: str = "username",
    descending: bool = False,
    offset: int = 0,
    limit: int | None = 25,
) -> tuple[list[dict[str, Any]], int]:
    """Users for the admin list and the total matching. q matches part of the username,
    display name or email (bound parameter, LIKE wildcards literal). Deleted users are left
    out unless status asks for them. sort: username | name | role | status | created |
    last_login (username breaks ties; never-signed-in users last)."""
    where = []
    if q:
        where.append(
            or_(
                users.c.username.icontains(q, autoescape=True),
                users.c.display_name.icontains(q, autoescape=True),
                users.c.email.icontains(q, autoescape=True),
            )
        )
    if role:
        _check_choice(role, ROLES, "role")
        where.append(users.c.role == role)
    if status is None:
        where.append(users.c.status != "deleted")
    else:
        wanted = [status] if isinstance(status, str) else list(status)
        for s in wanted:
            _check_choice(s, STATUSES, "status")
        where.append(users.c.status.in_(wanted))
    if sort not in USER_SORT_COLUMNS:
        raise ValueError("unknown sort")
    column = USER_SORT_COLUMNS[sort]
    order = (column.desc() if descending else column.asc()).nulls_last()
    total = conn.execute(select(func.count()).select_from(users).where(*where)).scalar()
    query = select(users).where(*where).order_by(order, func.lower(users.c.username)).offset(offset)
    if limit is not None:
        query = query.limit(limit)
    return _rows(conn, query), int(total or 0)


def update_user(conn: Connection, user_id: str, **fields: Any) -> bool:
    """Change allow-listed fields (UPDATABLE_USER_FIELDS) and updated_at. Returns False when
    no such user. Any other field (id, username, created_*) raises ValueError."""
    unknown = set(fields) - UPDATABLE_USER_FIELDS
    if unknown:
        raise ValueError(f"fields not updatable: {sorted(unknown)}")
    if "role" in fields:
        _check_choice(fields["role"], ROLES, "role")
    if "status" in fields:
        _check_choice(fields["status"], STATUSES, "status")
    if "email" in fields:
        fields["email"] = _clean_email(fields["email"])
    if "display_name" in fields:
        fields["display_name"] = _clean_display_name(fields["display_name"])
    result = conn.execute(
        update(users).where(users.c.id == user_id).values(**fields, updated_at=utcnow())
    )
    return result.rowcount == 1


def count_active_admins(conn: Connection, *, for_update: bool = False) -> int:
    """Active admins. With for_update the rows are locked until the transaction ends
    (Postgres; SQLite ignores it), so two admins demoting each other cannot both win.
    Rows are counted in Python: Postgres refuses FOR UPDATE on an aggregate."""
    query = select(users.c.id).where(users.c.role == "admin", users.c.status == "active")
    if for_update:
        query = query.with_for_update()
    return len(conn.execute(query).all())


# --- invite and reset tokens -----------------------------------------------------------


def add_token(
    conn: Connection,
    *,
    user_id: str,
    purpose: str,
    token_hash: str,
    expires_at: datetime,
    created_by: str | None = None,
) -> int:
    """Store a token's SHA-256 (64 lower-case hex), never the token. Returns the row id."""
    _check_choice(purpose, TOKEN_PURPOSES, "token purpose")
    if not TOKEN_HASH_RE.fullmatch(token_hash):
        raise ValueError("token_hash must be a SHA-256 hex digest")
    result = conn.execute(
        insert(auth_tokens).values(
            user_id=user_id,
            purpose=purpose,
            token_hash=token_hash,
            created_at=utcnow(),
            expires_at=expires_at,
            created_by=created_by,
        )
    )
    return int(result.inserted_primary_key[0])


def find_token_by_hash(conn: Connection, token_hash: str) -> dict[str, Any] | None:
    """The token row, used or not, expired or not: the caller checks purpose, used_at and
    expires_at and answers the same way for every failure."""
    return _one(conn, select(auth_tokens).where(auth_tokens.c.token_hash == token_hash))


def mark_token_used(conn: Connection, token_id: int) -> bool:
    """Mark a token used. Only one caller can win: False when it was already used (a double
    click or a parallel request)."""
    result = conn.execute(
        update(auth_tokens)
        .where(auth_tokens.c.id == token_id, auth_tokens.c.used_at.is_(None))
        .values(used_at=utcnow())
    )
    return result.rowcount == 1


def delete_tokens(conn: Connection, user_id: str, purpose: str | None = None) -> int:
    """Delete a user's tokens of one purpose (or all). Returns how many were deleted."""
    query = auth_tokens.delete().where(auth_tokens.c.user_id == user_id)
    if purpose is not None:
        _check_choice(purpose, TOKEN_PURPOSES, "token purpose")
        query = query.where(auth_tokens.c.purpose == purpose)
    return int(conn.execute(query).rowcount or 0)


# --- audit log (append-only: add and list, nothing else) -------------------------------


def add_audit_event(
    conn: Connection,
    *,
    action: str,
    outcome: str,
    actor_id: str | None = None,
    actor_username: str | None = None,
    target_type: str | None = None,
    target_id: str | None = None,
    target_label: str | None = None,
    ip: str | None = None,
    user_agent: str | None = None,
    details: dict[str, Any] | None = None,
    at: datetime | None = None,
) -> int:
    """Append one audit row; returns its id. Which detail keys an action may carry is
    checked by the caller (accounts/audit.py, ACC-04); never pass passwords, tokens,
    hashes, notes, chat or document text."""
    if not action or len(action) > 64:
        raise ValueError("action must be 1-64 characters")
    _check_choice(outcome, AUDIT_OUTCOMES, "audit outcome")
    if target_type is not None:
        _check_choice(target_type, AUDIT_TARGET_TYPES, "audit target type")
    result = conn.execute(
        insert(audit_events).values(
            at=at or utcnow(),
            actor_id=actor_id,
            actor_username=actor_username,
            action=action,
            target_type=target_type,
            target_id=target_id,
            target_label=target_label[:100] if target_label else target_label,
            outcome=outcome,
            ip=ip[:45] if ip else ip,
            user_agent=user_agent[:200] if user_agent else user_agent,
            details=dict(details or {}),
        )
    )
    return int(result.inserted_primary_key[0])


def list_audit_events(
    conn: Connection,
    *,
    since: datetime | None = None,
    until: datetime | None = None,
    actor: str | None = None,
    action: str | None = None,
    target: str | None = None,
    user: str | None = None,
    offset: int = 0,
    limit: int | None = 50,
) -> tuple[list[dict[str, Any]], int]:
    """Audit rows newest first and the total matching. since is inclusive, until exclusive.
    actor matches the actor's id or username, target the target's id or label (usernames in
    any letter case), user either of them: what a person did and what was done to them."""
    where = []
    if since is not None:
        where.append(audit_events.c.at >= since)
    if until is not None:
        where.append(audit_events.c.at < until)
    if actor:
        where.append(
            or_(
                audit_events.c.actor_id == actor,
                func.lower(audit_events.c.actor_username) == func.lower(actor),
            )
        )
    if action:
        where.append(audit_events.c.action == action)
    if target:
        where.append(
            or_(
                audit_events.c.target_id == target,
                func.lower(audit_events.c.target_label) == func.lower(target),
            )
        )
    if user:
        where.append(
            or_(
                audit_events.c.actor_id == user,
                func.lower(audit_events.c.actor_username) == func.lower(user),
                and_(
                    audit_events.c.target_type == "user",
                    or_(
                        audit_events.c.target_id == user,
                        func.lower(audit_events.c.target_label) == func.lower(user),
                    ),
                ),
            )
        )
    total = conn.execute(select(func.count()).select_from(audit_events).where(*where)).scalar()
    query = (
        select(audit_events)
        .where(*where)
        .order_by(audit_events.c.at.desc(), audit_events.c.id.desc())
        .offset(offset)
    )
    if limit is not None:
        query = query.limit(limit)
    return _rows(conn, query), int(total or 0)


# --- signed-in sessions (ACC-19) --------------------------------------------------------

SESSION_ID_RE = re.compile(r"ses_[0-9a-f]{32}")


def new_session_id() -> str:
    return "ses_" + secrets.token_hex(16)


def create_session(
    conn: Connection,
    *,
    user_id: str,
    session_version: int,
    ip: str | None = None,
    user_agent: str | None = None,
    now: datetime | None = None,
) -> str:
    """Insert a session row at sign-in and return its id (the token's sid claim)."""
    now = now or utcnow()
    session_id = new_session_id()
    conn.execute(
        insert(user_sessions).values(
            id=session_id,
            user_id=user_id,
            session_version=session_version,
            created_at=now,
            last_seen_at=now,
            ip=ip[:45] if ip else None,
            user_agent=user_agent[:200] if user_agent else None,
        )
    )
    return session_id


def get_session(conn: Connection, session_id: str) -> dict[str, Any] | None:
    if not SESSION_ID_RE.fullmatch(session_id or ""):
        return None  # matches no row anyway; skips a query for junk input
    return _one(conn, select(user_sessions).where(user_sessions.c.id == session_id))


def touch_session(conn: Connection, session_id: str, now: datetime | None = None) -> None:
    conn.execute(
        update(user_sessions)
        .where(user_sessions.c.id == session_id)
        .values(last_seen_at=now or utcnow())
    )


def list_sessions(conn: Connection, user_id: str) -> list[dict[str, Any]]:
    """One user's sessions, newest sign-in first."""
    return _rows(
        conn,
        select(user_sessions)
        .where(user_sessions.c.user_id == user_id)
        .order_by(user_sessions.c.created_at.desc(), user_sessions.c.id),
    )


def revoke_session(
    conn: Connection, user_id: str, session_id: str, now: datetime | None = None
) -> bool:
    """End one of this user's sessions. False when no unrevoked row with this id belongs
    to the user (another user's sid is never touched)."""
    result = conn.execute(
        update(user_sessions)
        .where(
            user_sessions.c.id == session_id,
            user_sessions.c.user_id == user_id,
            user_sessions.c.revoked_at.is_(None),
        )
        .values(revoked_at=now or utcnow())
    )
    return result.rowcount == 1


def revoke_all_sessions(conn: Connection, user_id: str, now: datetime | None = None) -> int:
    """Mark every open session row of a user ended (sign out everywhere)."""
    result = conn.execute(
        update(user_sessions)
        .where(user_sessions.c.user_id == user_id, user_sessions.c.revoked_at.is_(None))
        .values(revoked_at=now or utcnow())
    )
    return int(result.rowcount or 0)


def delete_sessions_before(conn: Connection, before: datetime) -> int:
    """Clean up: delete session rows last seen before `before` (any user)."""
    result = conn.execute(user_sessions.delete().where(user_sessions.c.last_seen_at < before))
    return int(result.rowcount or 0)


def session_is_open(row: dict[str, Any] | None, user: dict[str, Any]) -> bool:
    """Is this session row usable for this (active) user: theirs, not revoked, and from
    their current session version (a bump ends every older row without touching it)?"""
    return (
        row is not None
        and row["user_id"] == user["id"]
        and row["revoked_at"] is None
        and row["session_version"] == user["session_version"]
    )
