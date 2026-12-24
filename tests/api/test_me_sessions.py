"""Signed-in sessions (Reviewer Accounts Guide ch. 10, ACC-19): GET /me/sessions, POST
/me/sessions/{sid}/revoke, the session row made at sign-in and its checks.

What matters: a sign-in opens one row with the browser's address and user agent (never the
token); a person sees and ends only their own sessions (another user's sid is 404, the same
as an unknown one); an ended session is refused at its next API call (X-Session-Id) and at
its next re-check (/internal/auth/session); sign out everywhere and any session_version bump
end every row; old rows are cleaned up at sign-in.
"""

from __future__ import annotations

import re
from datetime import timedelta

import pytest
from sqlalchemy import update

from priorauth.accounts.passwords import hash_password
from priorauth.api.routes import internal_auth
from priorauth.storage.accounts import (
    create_session,
    get_session,
    list_audit_events,
    list_sessions,
    user_sessions,
    users,
    utcnow,
)

from .support import assert_error, make_api

PASSWORD = "copper kettle harbor evening"  # gitleaks:allow (test password)
CHROME = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0 Safari/537.36"
SAFARI = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) Version/18.1 Mobile Safari/604.1"


@pytest.fixture
def api(tmp_path):
    api = make_api(tmp_path)
    with api.db.engine.begin() as conn:
        conn.execute(update(users).values(password_hash=hash_password(PASSWORD)))
    return api


def sign_in(api, role="reviewer", ip="203.0.113.7", agent=CHROME) -> str:
    """Sign in through /internal/auth/login as the Next.js server does; returns the sid."""
    r = api.post(
        "/internal/auth/login",
        role=None,
        json={"username": api.users[role]["username"], "password": PASSWORD},
        headers={"X-Client-IP": ip, "X-Client-User-Agent": agent, "User-Agent": "node"},
    )
    assert r.status_code == 200, r.text
    return r.json()["session_id"]


def as_session(api, sid, role="reviewer") -> dict:
    """The identity headers of a signed-in session (what the proxy sends)."""
    return {**api.identity(role), "X-Session-Id": sid}


def recheck(api, sid, role="reviewer"):
    user = api.users[role]
    return api.post(
        "/internal/auth/session",
        role=None,
        json={"user_id": user["id"], "session_version": user["session_version"], "session_id": sid},
    )


def sessions(api, sid, role="reviewer") -> list[dict]:
    r = api.get("/me/sessions", role=role, headers=as_session(api, sid, role))
    assert r.status_code == 200, r.text
    return r.json()["items"]


def revoke(api, sid, target, role="reviewer"):
    return api.post(f"/me/sessions/{target}/revoke", role=role, headers=as_session(api, sid, role))


def bump_version(api, role="reviewer"):
    """What a password change, disable or role change does to the user row."""
    with api.db.engine.begin() as conn:
        conn.execute(
            update(users)
            .where(users.c.id == api.users[role]["id"])
            .values(session_version=users.c.session_version + 1)
        )
    api.users[role]["session_version"] += 1


# --- sign-in opens a row ---------------------------------------------------------------


def test_sign_in_opens_one_row_with_the_browsers_address_and_agent(api):
    sid = sign_in(api)
    assert re.fullmatch(r"ses_[0-9a-f]{32}", sid)
    with api.db.engine.connect() as conn:
        (row,) = list_sessions(conn, api.users["reviewer"]["id"])
    assert row["id"] == sid and row["revoked_at"] is None
    assert row["ip"] == "203.0.113.7"
    assert row["user_agent"] == CHROME  # the browser's, not the Next.js server's "node"
    assert row["session_version"] == 1
    assert row["created_at"] == row["last_seen_at"]


def test_a_failed_sign_in_opens_no_row(api):
    r = api.post(
        "/internal/auth/login",
        role=None,
        json={"username": "reviewer1", "password": "not the password at all"},
    )
    assert r.status_code == 401
    with api.db.engine.connect() as conn:
        assert list_sessions(conn, api.users["reviewer"]["id"]) == []


def test_a_long_user_agent_is_cut_to_200(api):
    sid = sign_in(api, agent="x" * 500)
    with api.db.engine.connect() as conn:
        assert len(get_session(conn, sid)["user_agent"]) == 200


def test_sign_in_deletes_rows_not_seen_for_30_days(api):
    now = utcnow()
    with api.db.engine.begin() as conn:
        old = create_session(
            conn,
            user_id=api.users["viewer"]["id"],
            session_version=1,
            now=now - timedelta(days=31),
        )
        recent = create_session(
            conn,
            user_id=api.users["viewer"]["id"],
            session_version=1,
            now=now - timedelta(days=29),
        )
    sign_in(api)  # any user's sign-in cleans up
    with api.db.engine.connect() as conn:
        assert get_session(conn, old) is None
        assert get_session(conn, recent) is not None


# --- GET /me/sessions ------------------------------------------------------------------


def test_list_is_newest_first_and_marks_this_device(api, monkeypatch):
    start = utcnow()
    monkeypatch.setattr(internal_auth, "_now", lambda: start - timedelta(hours=1))
    phone = sign_in(api, ip="198.51.100.4", agent=SAFARI)
    monkeypatch.setattr(internal_auth, "_now", lambda: start)
    laptop = sign_in(api)
    items = sessions(api, laptop)
    assert [s["id"] for s in items] == [laptop, phone]
    assert [s["current"] for s in items] == [True, False]
    assert [s["status"] for s in items] == ["active", "active"]
    assert items[1]["ip"] == "198.51.100.4" and items[1]["user_agent"] == SAFARI
    assert set(items[0]) == {
        "id",
        "created_at",
        "last_seen_at",
        "ip",
        "user_agent",
        "status",
        "current",
    }


def test_list_shows_only_my_own_sessions(api):
    mine = sign_in(api)
    sign_in(api, role="viewer")
    assert [s["id"] for s in sessions(api, mine)] == [mine]


@pytest.mark.parametrize("role", ["admin", "reviewer", "viewer"])
def test_every_role_lists_its_sessions(api, role):
    sid = sign_in(api, role=role)
    assert [s["id"] for s in sessions(api, sid, role)] == [sid]


def test_idle_and_too_old_sessions_show_as_expired(api, monkeypatch):
    now = utcnow()
    user_id = api.users["reviewer"]["id"]
    with api.db.engine.begin() as conn:
        idle = create_session(
            conn, user_id=user_id, session_version=1, now=now - timedelta(hours=9)
        )
        old = create_session(
            conn, user_id=user_id, session_version=1, now=now - timedelta(hours=13)
        )
        conn.execute(
            update(user_sessions)
            .where(user_sessions.c.id == old)
            .values(last_seen_at=now - timedelta(minutes=2))
        )
    current = sign_in(api)
    status = {s["id"]: s["status"] for s in sessions(api, current)}
    assert status == {current: "active", idle: "expired", old: "expired"}


def test_a_version_bump_shows_older_rows_as_ended(api):
    old = sign_in(api)
    bump_version(api)
    new = sign_in(api)
    status = {s["id"]: s["status"] for s in sessions(api, new)}
    assert status == {new: "active", old: "ended"}


# --- POST /me/sessions/{sid}/revoke ----------------------------------------------------


def test_revoking_another_device_ends_it_at_its_next_call_and_recheck(api):
    phone = sign_in(api, agent=SAFARI)
    laptop = sign_in(api)
    assert api.get("/me", headers=as_session(api, phone)).status_code == 200

    r = revoke(api, laptop, phone)
    assert r.status_code == 204, r.text

    assert_error(api.get("/me", headers=as_session(api, phone)), 401, "session_revoked")
    assert_error(recheck(api, phone), 401, "session_revoked")
    assert api.get("/me", headers=as_session(api, laptop)).status_code == 200
    assert recheck(api, laptop).status_code == 200
    status = {s["id"]: s["status"] for s in sessions(api, laptop)}
    assert status == {laptop: "active", phone: "ended"}
    (event,) = [e for e in list_audit_events_all(api) if e["action"] == "auth.session_revoked"]
    assert event["details"] == {"reason": "one"}
    assert event["actor_id"] == api.users["reviewer"]["id"]
    assert phone not in str(event)  # the sid is not stored in the audit log


def test_another_users_session_is_404_and_untouched(api):
    mine = sign_in(api)
    theirs = sign_in(api, role="viewer")
    assert_error(revoke(api, mine, theirs), 404, "session_not_found")
    with api.db.engine.connect() as conn:
        assert get_session(conn, theirs)["revoked_at"] is None
    assert recheck(api, theirs, role="viewer").status_code == 200


@pytest.mark.parametrize("target", ["ses_" + "0" * 32, "junk", "x" * 300])
def test_an_unknown_session_is_the_same_404(api, target):
    mine = sign_in(api)
    assert_error(revoke(api, mine, target), 404, "session_not_found")


def test_revoking_twice_is_fine_and_audited_once(api):
    phone = sign_in(api)
    laptop = sign_in(api)
    assert revoke(api, laptop, phone).status_code == 204
    assert revoke(api, laptop, phone).status_code == 204
    events = [e for e in list_audit_events_all(api) if e["action"] == "auth.session_revoked"]
    assert len(events) == 1


def test_revoking_this_session_ends_it(api):
    sid = sign_in(api)
    assert revoke(api, sid, sid).status_code == 204
    assert_error(api.get("/me", headers=as_session(api, sid)), 401, "session_revoked")


def test_ids_in_a_body_are_not_read(api):
    mine = sign_in(api)
    theirs = sign_in(api, role="viewer")
    r = api.post(
        f"/me/sessions/{mine}/revoke",
        headers=as_session(api, mine),
        json={"user_id": api.users["viewer"]["id"], "session_id": theirs},
    )
    assert r.status_code == 204
    with api.db.engine.connect() as conn:
        assert get_session(conn, theirs)["revoked_at"] is None


# --- the session id on every API call and re-check -------------------------------------


def test_a_session_id_of_another_user_is_refused(api):
    theirs = sign_in(api, role="viewer")
    assert_error(api.get("/me", headers=as_session(api, theirs)), 401, "session_revoked")
    assert_error(recheck(api, theirs), 401, "session_revoked")


def test_an_unknown_session_id_is_refused(api):
    unknown = "ses_" + "1" * 32
    assert_error(api.get("/me", headers=as_session(api, unknown)), 401, "session_revoked")
    assert_error(recheck(api, unknown), 401, "session_revoked")


def test_a_version_bump_ends_the_session_row_too(api):
    sid = sign_in(api)
    bump_version(api)  # the headers now carry the new version: only the row is out of date
    assert_error(api.get("/me", headers=as_session(api, sid)), 401, "session_revoked")
    assert_error(recheck(api, sid), 401, "session_revoked")


def test_recheck_records_last_seen(api, monkeypatch):
    sid = sign_in(api)
    later = utcnow() + timedelta(minutes=5)
    monkeypatch.setattr(internal_auth, "_now", lambda: later)
    assert recheck(api, sid).status_code == 200
    with api.db.engine.connect() as conn:
        assert get_session(conn, sid)["last_seen_at"] == later


def test_a_token_from_before_acc19_without_a_sid_still_works(api):
    """Version-only check until such a token expires (12 h at most)."""
    assert api.get("/me").status_code == 200  # no X-Session-Id
    user = api.users["reviewer"]
    r = api.post(
        "/internal/auth/session",
        role=None,
        json={"user_id": user["id"], "session_version": user["session_version"]},
    )
    assert r.status_code == 200


def test_sign_out_everywhere_ends_every_row(api):
    phone = sign_in(api, agent=SAFARI)
    laptop = sign_in(api)
    r = api.post("/me/sign-out-everywhere", headers=as_session(api, laptop))
    assert r.status_code == 204
    with api.db.engine.connect() as conn:
        rows = list_sessions(conn, api.users["reviewer"]["id"])
    assert {row["id"] for row in rows} == {phone, laptop}
    assert all(row["revoked_at"] is not None for row in rows)


def list_audit_events_all(api) -> list[dict]:
    with api.db.engine.connect() as conn:
        items, _ = list_audit_events(conn, limit=500)
    return items
