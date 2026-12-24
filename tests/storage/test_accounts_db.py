"""Account tables (users, auth_tokens, audit_events) on in-memory SQLite, and on Postgres
when PRIORAUTH_TEST_DATABASE_URL is set (CI sets it to a service container)."""

import hashlib
import os
from datetime import UTC, datetime, timedelta

import pytest

pytest.importorskip("sqlalchemy")

from sqlalchemy import create_engine, insert, inspect, select
from sqlalchemy.exc import IntegrityError

from priorauth.storage import accounts
from priorauth.storage.accounts import (
    add_audit_event,
    add_token,
    audit_events,
    auth_tokens,
    count_active_admins,
    create_session,
    create_user,
    delete_sessions_before,
    delete_tokens,
    find_token_by_hash,
    get_session,
    get_user,
    get_user_by_email,
    get_user_by_username,
    list_audit_events,
    list_sessions,
    list_users,
    mark_token_used,
    revoke_all_sessions,
    revoke_session,
    session_is_open,
    touch_session,
    update_user,
    user_sessions,
    users,
)
from priorauth.storage.db import Database, cases, metadata

POSTGRES_URL_ENV = "PRIORAUTH_TEST_DATABASE_URL"
ACCOUNT_TABLES = (audit_events, auth_tokens, user_sessions, users)  # delete order: users last


def _clear(db: Database) -> None:
    with db.engine.begin() as conn:
        for table in ACCOUNT_TABLES:
            conn.execute(table.delete())


@pytest.fixture(params=["sqlite", "postgres"])
def db(request):
    if request.param == "sqlite":
        d = Database("sqlite://")
    else:
        url = os.environ.get(POSTGRES_URL_ENV)
        if not url:
            pytest.skip(f"{POSTGRES_URL_ENV} not set")
        d = Database(url)
    d.create_all()
    _clear(d)
    yield d
    _clear(d)
    d.engine.dispose()


def _sha(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _user(conn, username="reviewer1", **kw):
    kw.setdefault("display_name", username.title())
    kw.setdefault("role", "reviewer")
    return create_user(conn, username=username, **kw)


# --- users ------------------------------------------------------------------------------


def test_create_and_find_a_user_in_any_letter_case(db):
    with db.engine.begin() as conn:
        u = _user(conn, "Reviewer1", email="A.Reviewer@Example.org", status="active")
        assert u["id"].startswith("usr_") and len(u["id"]) == 28
        assert (u["role"], u["status"], u["session_version"], u["failed_attempts"]) == (
            "reviewer",
            "active",
            1,
            0,
        )
        assert get_user(conn, u["id"])["username"] == "Reviewer1"
        assert get_user_by_username(conn, "reviewer1")["id"] == u["id"]
        assert get_user_by_username(conn, "REVIEWER1")["id"] == u["id"]
        assert get_user_by_email(conn, "a.reviewer@example.ORG")["id"] == u["id"]
        assert get_user_by_username(conn, "nobody") is None
        assert get_user_by_email(conn, "") is None
        assert get_user(conn, "usr_missing") is None


def test_user_ids_are_random(db):
    with db.engine.begin() as conn:
        ids = {_user(conn, f"user{i}")["id"] for i in range(5)}
    assert len(ids) == 5


@pytest.mark.parametrize("other", ["reviewer1", "REVIEWER1", "Reviewer1"])
def test_duplicate_username_in_any_case_fails(db, other):
    with db.engine.begin() as conn:
        _user(conn, "reviewer1")
    with pytest.raises(IntegrityError), db.engine.begin() as conn:
        _user(conn, other)


def test_duplicate_email_in_any_case_fails_but_empty_emails_may_repeat(db):
    with db.engine.begin() as conn:
        _user(conn, "a", email="carla@example.org")
        _user(conn, "b")  # no email
        _user(conn, "c", email="")  # stored as NULL, not ""
        assert get_user_by_username(conn, "c")["email"] is None
    with pytest.raises(IntegrityError), db.engine.begin() as conn:
        _user(conn, "d", email="Carla@Example.org")


def test_a_deleted_users_username_still_blocks_a_new_one(db):
    with db.engine.begin() as conn:
        u = _user(conn, "cnew", email="c@example.org", status="active")
        update_user(
            conn,
            u["id"],
            status="deleted",
            email=None,
            password_hash=None,
            deleted_at=datetime.now(UTC),
        )
    with pytest.raises(IntegrityError), db.engine.begin() as conn:
        _user(conn, "CNew")
    with db.engine.begin() as conn:  # the freed email may be used again
        _user(conn, "cnew2", email="c@example.org")


@pytest.mark.parametrize(
    "kwargs",
    [
        {"username": "bad name"},
        {"username": "x" * 65},
        {"username": ""},
        {"username": "a/b"},
        {"role": "superuser"},
        {"status": "pending"},
        {"display_name": "   "},
        {"display_name": "x" * 101},
        {"email": "x" * 255},
    ],
)
def test_create_user_rejects_bad_values(db, kwargs):
    values = {"username": "ok.user-1_", "display_name": "OK", "role": "viewer"} | kwargs
    with pytest.raises(ValueError), db.engine.begin() as conn:
        create_user(conn, **values)


def test_times_are_utc_aware(db):
    with db.engine.begin() as conn:
        u = _user(conn)
        login = datetime(2026, 12, 17, 9, 12, tzinfo=UTC)
        update_user(conn, u["id"], last_login_at=login)
        row = get_user(conn, u["id"])
    for column in ("created_at", "updated_at", "last_login_at"):
        assert row[column].utcoffset() == timedelta(0), column
    assert row["last_login_at"] == login


def test_a_time_in_another_zone_is_stored_as_utc(db):
    from zoneinfo import ZoneInfo

    local = datetime(2026, 12, 17, 10, 12, tzinfo=ZoneInfo("Europe/Berlin"))
    with db.engine.begin() as conn:
        u = _user(conn)
        update_user(conn, u["id"], locked_until=local)
        assert get_user(conn, u["id"])["locked_until"] == datetime(2026, 12, 17, 9, 12, tzinfo=UTC)


def test_naive_times_are_refused(db):
    with db.engine.begin() as conn:
        u = _user(conn)
    with pytest.raises(Exception, match="naive"), db.engine.begin() as conn:
        update_user(conn, u["id"], locked_until=datetime(2026, 12, 17, 9, 0))


def test_update_user_changes_allowed_fields_and_updated_at(db):
    with db.engine.begin() as conn:
        u = _user(conn)
        assert update_user(
            conn, u["id"], role="viewer", session_version=2, display_name="  Dr. A. Reviewer "
        )
        row = get_user(conn, u["id"])
        assert (row["role"], row["session_version"], row["display_name"]) == (
            "viewer",
            2,
            "Dr. A. Reviewer",
        )
        assert row["updated_at"] >= u["updated_at"]
        assert update_user(conn, "usr_missing", role="viewer") is False


@pytest.mark.parametrize(
    "fields",
    [
        {"username": "renamed"},
        {"id": "usr_x"},
        {"created_at": datetime.now(UTC)},
        {"created_by": "usr_x"},
        {"updated_at": datetime.now(UTC)},
        {"role": "root"},
        {"status": "gone"},
    ],
)
def test_update_user_refuses_other_fields_and_values(db, fields):
    with db.engine.begin() as conn:
        u = _user(conn)
    with pytest.raises(ValueError), db.engine.begin() as conn:
        update_user(conn, u["id"], **fields)
    with db.engine.begin() as conn:
        assert get_user(conn, u["id"]) == u  # nothing changed


def _seed_list(conn):
    _user(conn, "areviewer", display_name="A. Reviewer", email="a@x.org", status="active")
    admin = _user(conn, "badmin", display_name="B. Admin", role="admin", status="active")
    _user(conn, "cnew", display_name="Carla New", email="carla@x.org")
    _user(conn, "dguest", display_name="D. Guest", role="viewer", status="disabled")
    gone = _user(conn, "egone", display_name="E. Gone", status="active")
    update_user(conn, gone["id"], status="deleted")
    update_user(conn, admin["id"], last_login_at=datetime(2026, 12, 17, 8, 40, tzinfo=UTC))


def test_list_users_hides_deleted_unless_asked(db):
    with db.engine.begin() as conn:
        _seed_list(conn)
        rows, total = list_users(conn)
        assert total == 4 and [r["username"] for r in rows] == [
            "areviewer",
            "badmin",
            "cnew",
            "dguest",
        ]
        rows, total = list_users(conn, status="deleted")
        assert total == 1 and rows[0]["username"] == "egone"
        rows, total = list_users(conn, status=["active", "invited"])
        assert {r["username"] for r in rows} == {"areviewer", "badmin", "cnew"} and total == 3


def test_list_users_search_role_sort_and_paging(db):
    with db.engine.begin() as conn:
        _seed_list(conn)
        assert [r["username"] for r in list_users(conn, q="CARLA")[0]] == ["cnew"]  # email/name
        assert [r["username"] for r in list_users(conn, q="guest")[0]] == ["dguest"]
        assert list_users(conn, q="%") == ([], 0)  # LIKE wildcards are literal
        assert [r["username"] for r in list_users(conn, role="admin")[0]] == ["badmin"]
        by_name = [r["display_name"] for r in list_users(conn, sort="name", descending=True)[0]]
        assert by_name == ["D. Guest", "Carla New", "B. Admin", "A. Reviewer"]
        last = [r["username"] for r in list_users(conn, sort="last_login", descending=True)[0]]
        assert last[0] == "badmin"  # never-signed-in users come last either way
        last = [r["username"] for r in list_users(conn, sort="last_login")[0]]
        assert last[0] == "badmin"
        rows, total = list_users(conn, offset=3, limit=2)
        assert total == 4 and [r["username"] for r in rows] == ["dguest"]
        assert len(list_users(conn, limit=None)[0]) == 4


@pytest.mark.parametrize("kwargs", [{"sort": "password_hash"}, {"role": "x"}, {"status": "x"}])
def test_list_users_rejects_unknown_choices(db, kwargs):
    with pytest.raises(ValueError), db.engine.begin() as conn:
        list_users(conn, **kwargs)


def test_count_active_admins(db):
    with db.engine.begin() as conn:
        assert count_active_admins(conn) == 0
        a = _user(conn, "admin1", role="admin", status="active")
        _user(conn, "admin2", role="admin", status="active")
        _user(conn, "admin3", role="admin")  # invited: not counted
        _user(conn, "rev", status="active")
        assert count_active_admins(conn) == 2
        update_user(conn, a["id"], status="disabled")
        assert count_active_admins(conn, for_update=True) == 1


# --- tokens -----------------------------------------------------------------------------


def test_tokens_are_stored_by_hash_and_used_once(db):
    expires = datetime.now(UTC) + timedelta(hours=72)
    with db.engine.begin() as conn:
        u = _user(conn)
        token_id = add_token(
            conn,
            user_id=u["id"],
            purpose="invite",
            token_hash=_sha("secret-token"),
            expires_at=expires,
            created_by="usr_admin",
        )
        row = find_token_by_hash(conn, _sha("secret-token"))
        assert (row["id"], row["user_id"], row["purpose"], row["used_at"]) == (
            token_id,
            u["id"],
            "invite",
            None,
        )
        assert row["expires_at"] == expires and row["created_at"].utcoffset() == timedelta(0)
        assert "secret-token" not in {str(v) for v in row.values()}
        assert find_token_by_hash(conn, _sha("other")) is None
        assert mark_token_used(conn, token_id) is True
        assert mark_token_used(conn, token_id) is False  # a second use (double click) loses
        assert find_token_by_hash(conn, _sha("secret-token"))["used_at"] is not None


def test_token_hash_is_unique(db):
    expires = datetime.now(UTC) + timedelta(minutes=30)
    with db.engine.begin() as conn:
        u = _user(conn)
        add_token(conn, user_id=u["id"], purpose="reset", token_hash=_sha("t"), expires_at=expires)
    with pytest.raises(IntegrityError), db.engine.begin() as conn:
        add_token(conn, user_id=u["id"], purpose="reset", token_hash=_sha("t"), expires_at=expires)


@pytest.mark.parametrize(
    ("purpose", "token_hash"),
    [("login", "a" * 64), ("invite", "secret-token"), ("invite", "A" * 64), ("reset", "a" * 63)],
)
def test_add_token_rejects_bad_purpose_or_plain_tokens(db, purpose, token_hash):
    with db.engine.begin() as conn:
        u = _user(conn)
    with pytest.raises(ValueError), db.engine.begin() as conn:
        add_token(
            conn,
            user_id=u["id"],
            purpose=purpose,
            token_hash=token_hash,
            expires_at=datetime.now(UTC),
        )


def test_delete_tokens_by_user_and_purpose(db):
    expires = datetime.now(UTC) + timedelta(hours=1)
    with db.engine.begin() as conn:
        a, b = _user(conn, "a"), _user(conn, "b")
        for i, (user, purpose) in enumerate(
            [(a, "invite"), (a, "invite"), (a, "reset"), (b, "invite")]
        ):
            add_token(
                conn,
                user_id=user["id"],
                purpose=purpose,
                token_hash=_sha(str(i)),
                expires_at=expires,
            )
        assert delete_tokens(conn, a["id"], "invite") == 2
        assert find_token_by_hash(conn, _sha("2"))["purpose"] == "reset"
        assert delete_tokens(conn, a["id"]) == 1
        assert find_token_by_hash(conn, _sha("3"))["user_id"] == b["id"]  # other users untouched


# --- audit log --------------------------------------------------------------------------


def _event(conn, minute, action="user.role_changed", **kw):
    at = datetime(2026, 12, 17, 9, minute, tzinfo=UTC)
    kw.setdefault("outcome", "success")
    return add_audit_event(conn, action=action, at=at, **kw)


def test_audit_event_round_trip_and_cut_lengths(db):
    with db.engine.begin() as conn:
        event_id = _event(
            conn,
            14,
            actor_id="usr_admin",
            actor_username="admin",
            target_type="user",
            target_id="usr_r1",
            target_label="reviewer1",
            ip="203.0.113.7",
            user_agent="x" * 500,
            details={"from": "reviewer", "to": "viewer"},
        )
        rows, total = list_audit_events(conn)
    assert total == 1
    row = rows[0]
    assert row["id"] == event_id and row["action"] == "user.role_changed"
    assert row["at"] == datetime(2026, 12, 17, 9, 14, tzinfo=UTC)
    assert row["details"] == {"from": "reviewer", "to": "viewer"}
    assert len(row["user_agent"]) == 200


def test_audit_defaults_now_and_empty_details(db):
    before = datetime.now(UTC)
    with db.engine.begin() as conn:
        add_audit_event(conn, action="auth.login_failed", outcome="failure", ip="192.0.2.80")
        row = list_audit_events(conn)[0][0]
    assert row["at"] >= before - timedelta(seconds=1) and row["details"] == {}
    assert row["actor_id"] is None and row["actor_username"] is None


@pytest.mark.parametrize(
    "kwargs",
    [
        {"action": "", "outcome": "success"},
        {"action": "x" * 65, "outcome": "success"},
        {"action": "user.invited", "outcome": "ok"},
        {"action": "user.invited", "outcome": "success", "target_type": "packet"},
    ],
)
def test_add_audit_event_rejects_bad_values(db, kwargs):
    with pytest.raises(ValueError), db.engine.begin() as conn:
        add_audit_event(conn, **kwargs)


def test_list_audit_events_filters_newest_first_and_pages(db):
    with db.engine.begin() as conn:
        _event(conn, 3, action="auth.login_failed", outcome="failure")
        _event(
            conn, 12, action="auth.login_succeeded", actor_id="usr_r1", actor_username="reviewer1"
        )
        _event(
            conn,
            14,
            actor_id="usr_a",
            actor_username="admin",
            target_type="user",
            target_id="usr_r1",
            target_label="reviewer1",
        )
        _event(
            conn,
            20,
            action="case.decided",
            actor_id="usr_r1",
            actor_username="reviewer1",
            target_type="case",
            target_id="case_7cba",
            target_label="case_7cba",
            details={"decision": "approved"},
        )
        rows, total = list_audit_events(conn)
        assert total == 4 and [r["at"].minute for r in rows] == [20, 14, 12, 3]
        assert list_audit_events(conn, actor="REVIEWER1")[1] == 2
        assert list_audit_events(conn, actor="usr_a")[1] == 1
        assert list_audit_events(conn, action="case.decided")[0][0]["target_id"] == "case_7cba"
        assert list_audit_events(conn, target="Reviewer1")[1] == 1
        assert list_audit_events(conn, target="usr_r1")[1] == 1
        since = datetime(2026, 12, 17, 9, 12, tzinfo=UTC)
        until = datetime(2026, 12, 17, 9, 20, tzinfo=UTC)
        window = list_audit_events(conn, since=since, until=until)[0]  # until is exclusive
        assert [r["at"].minute for r in window] == [14, 12]
        rows, total = list_audit_events(conn, offset=1, limit=2)
        assert total == 4 and [r["at"].minute for r in rows] == [14, 12]


def test_audit_log_has_no_update_or_delete_function():
    from priorauth.storage import db as db_module

    names = set(dir(accounts)) | set(dir(db_module)) | set(dir(Database))
    forbidden = [n for n in names if n.startswith(("update_audit", "delete_audit"))]
    assert forbidden == []


# --- create_all on an existing database -------------------------------------------------


def test_create_all_adds_account_tables_to_an_existing_sqlite_file(tmp_path):
    url = f"sqlite:///{(tmp_path / 'existing.db').as_posix()}"
    old_tables = [t for t in metadata.sorted_tables if t not in ACCOUNT_TABLES]
    engine = create_engine(url)
    metadata.create_all(engine, tables=old_tables)
    with engine.begin() as conn:
        conn.execute(insert(cases).values(case_id="case_001", status="saved"))
    assert "users" not in inspect(engine).get_table_names()
    engine.dispose()

    db = Database(url)
    db.create_all()
    try:
        assert {"users", "auth_tokens", "audit_events"} <= set(inspect(db.engine).get_table_names())
        with db.engine.connect() as conn:
            assert conn.execute(select(cases.c.status)).all() == [("saved",)]
        with db.engine.begin() as conn:
            _user(conn)
        db.create_all()  # idempotent
        with db.engine.connect() as conn:
            assert list_users(conn)[1] == 1
    finally:
        db.engine.dispose()


# --- signed-in sessions (ACC-19) --------------------------------------------------------


def test_session_rows_open_list_touch_and_revoke(db):
    t0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    with db.engine.begin() as conn:
        u = _user(conn, status="active")
        other = _user(conn, "viewer1", role="viewer", status="active")
        first = create_session(conn, user_id=u["id"], session_version=1, ip="10.0.0.1", now=t0)
        second = create_session(
            conn, user_id=u["id"], session_version=1, now=t0 + timedelta(hours=1)
        )
        theirs = create_session(conn, user_id=other["id"], session_version=1, now=t0)
        assert first.startswith("ses_") and len(first) == 36
        assert [s["id"] for s in list_sessions(conn, u["id"])] == [second, first]
        row = get_session(conn, first)
        assert row["created_at"] == t0 and row["created_at"].tzinfo is not None
        assert session_is_open(row, u)
        assert not session_is_open(get_session(conn, theirs), u)  # another user's row
        assert not session_is_open(row, {**u, "session_version": 2})  # after a bump

        touch_session(conn, first, t0 + timedelta(minutes=5))
        assert get_session(conn, first)["last_seen_at"] == t0 + timedelta(minutes=5)

        assert not revoke_session(conn, u["id"], theirs)  # never another user's row
        assert get_session(conn, theirs)["revoked_at"] is None
        assert revoke_session(conn, u["id"], first)
        assert not revoke_session(conn, u["id"], first)  # already ended
        assert not session_is_open(get_session(conn, first), u)

        assert revoke_all_sessions(conn, u["id"]) == 1  # only the open one left
        assert get_session(conn, theirs)["revoked_at"] is None


def test_get_session_ignores_malformed_ids(db):
    with db.engine.connect() as conn:
        assert get_session(conn, "") is None
        assert get_session(conn, "x" * 300) is None
        assert get_session(conn, "ses_" + "0" * 32) is None


def test_delete_sessions_before_removes_only_old_rows(db):
    now = datetime(2026, 12, 23, tzinfo=UTC)
    with db.engine.begin() as conn:
        u = _user(conn, status="active")
        old = create_session(conn, user_id=u["id"], session_version=1, now=now - timedelta(days=31))
        new = create_session(conn, user_id=u["id"], session_version=1, now=now - timedelta(days=1))
        assert delete_sessions_before(conn, now - timedelta(days=30)) == 1
        assert get_session(conn, old) is None and get_session(conn, new) is not None
        assert conn.execute(select(user_sessions.c.id)).scalars().all() == [new]
