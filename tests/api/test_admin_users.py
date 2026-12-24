"""Admin users API (Reviewer Accounts Guide ch. 4 and 5, ACC-09).

Every endpoint as admin, reviewer and viewer; the server's rules (last admin, no acting on
yourself, allowed status moves); session version bumps; one audit row per action, in the
same transaction as the change; soft delete; and no hash or token in any response.

Last admin through the API needs two requests at once: the caller is always an active admin
too, so one by one there are at least two. The rule itself is tested on the service with an
actor that is not an admin, and the race on Postgres (PRIORAUTH_TEST_DATABASE_URL).
"""

from __future__ import annotations

import json
import os
import threading
from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import insert, select

from priorauth.accounts.passwords import hash_password
from priorauth.accounts.tokens import hash_token
from priorauth.api.deps import CurrentUser
from priorauth.service import admin_users as service
from priorauth.service.admin_users import AdminError
from priorauth.storage.accounts import (
    audit_events,
    auth_tokens,
    create_user,
    get_user,
    list_audit_events,
    update_user,
    user_sessions,
    users,
    utcnow,
)
from priorauth.storage.db import Database, approvals

from .support import ROLES, assert_error, make_api

POSTGRES_URL_ENV = "PRIORAUTH_TEST_DATABASE_URL"
BCRYPT_HASH = "$2b$12$" + "a" * 53  # gitleaks:allow (shape only, not a real hash)
BASE = "https://app.example.org"
CARLA = {
    "username": "cnew",
    "display_name": "Carla New",
    "email": "carla@example.org",
    "role": "reviewer",
}


@pytest.fixture
def api(tmp_path):
    return make_api(tmp_path, email_mode="outbox", app_base_url=BASE)


def _row(api, user_id: str) -> dict:
    with api.db.engine.connect() as conn:
        return get_user(conn, user_id)


def _tokens(api, user_id: str, purpose: str | None = None) -> list[dict]:
    query = select(auth_tokens).where(auth_tokens.c.user_id == user_id)
    if purpose:
        query = query.where(auth_tokens.c.purpose == purpose)
    with api.db.engine.connect() as conn:
        return [dict(r._mapping) for r in conn.execute(query)]


def _audit(api, **filters) -> list[dict]:
    with api.db.engine.connect() as conn:
        return list_audit_events(conn, limit=None, **filters)[0]


def _outbox(api) -> list[dict]:
    folder = api.tmp_path / "cache" / "outbox"
    return [json.loads(p.read_text("utf-8")) for p in sorted(folder.glob("*.json"))]


def _add_user(api, username: str, role: str = "reviewer", status: str = "active", **kw) -> dict:
    with api.db.engine.begin() as conn:
        return create_user(
            conn,
            username=username,
            display_name=username.title(),
            role=role,
            status=status,
            **kw,
        )


def _invite(api, body: dict | None = None):
    return api.post("/admin/users", role="admin", json=body or CARLA)


def _token_of(url: str) -> str:
    return url.split("#t=", 1)[1]


# --- who may call ---------------------------------------------------------------------------

ENDPOINTS = [
    ("GET", "/admin/users", None),
    ("GET", "/admin/users/{id}", None),
    ("POST", "/admin/users", {**CARLA, "username": "x1", "email": "x1@example.org"}),
    ("POST", "/admin/users/{id}/invite", None),
    ("POST", "/admin/users/{id}/role", {"role": "viewer"}),
    ("POST", "/admin/users/{id}/disable", None),
    ("POST", "/admin/users/{id}/enable", None),
    ("POST", "/admin/users/{id}/unlock", None),
    ("POST", "/admin/users/{id}/password-reset", None),
    ("POST", "/admin/users/{id}/sign-out", None),
    ("POST", "/admin/users/{id}/delete", {"confirm_username": "target"}),
]


@pytest.mark.parametrize("role", ["reviewer", "viewer"])
@pytest.mark.parametrize(("method", "path", "body"), ENDPOINTS)
def test_reviewers_and_viewers_are_refused_and_nothing_changes(api, role, method, path, body):
    target = _add_user(api, "target")
    before = _row(api, target["id"])
    r = api.request(method, path.replace("{id}", target["id"]), role=role, json=body)
    assert_error(r, 403, "forbidden")
    assert _row(api, target["id"]) == before
    assert [e["action"] for e in _audit(api)] == ["access.denied"]


def test_an_admin_can_do_everything_in_order(api):
    r = _invite(api)
    assert r.status_code == 201, r.text
    user_id = r.json()["user"]["id"]
    steps = [
        ("GET", "/admin/users", None, 200),
        ("GET", f"/admin/users/{user_id}", None, 200),
        ("POST", f"/admin/users/{user_id}/invite", None, 200),
        ("POST", f"/admin/users/{user_id}/role", {"role": "viewer"}, 200),
    ]
    for method, path, body, code in steps:
        assert api.request(method, path, role="admin", json=body).status_code == code, path
    update_user_status(api, user_id, "active")  # as if Carla accepted the invite (ACC-11)
    for action in ("disable", "enable", "unlock", "password-reset", "sign-out"):
        r = api.post(f"/admin/users/{user_id}/{action}", role="admin")
        assert r.status_code == 200, (action, r.text)
    r = api.post(f"/admin/users/{user_id}/delete", role="admin", json={"confirm_username": "cnew"})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "deleted"


def update_user_status(api, user_id: str, status: str) -> None:
    with api.db.engine.begin() as conn:
        update_user(conn, user_id, status=status)


def test_unknown_user_is_404_on_every_endpoint(api):
    for method, path, body in ENDPOINTS:
        if "{id}" not in path:
            continue
        r = api.request(method, path.replace("{id}", "usr_nobody"), role="admin", json=body)
        assert_error(r, 404, "user_not_found")


# --- list and read ------------------------------------------------------------------------


def test_list_searches_filters_sorts_and_pages(api):
    _add_user(api, "anna", email="anna.smith@example.org")
    _add_user(api, "bob", role="viewer", status="disabled")
    _add_user(api, "gone", status="deleted")
    _invite(api)

    def names(**params) -> list[str]:
        r = api.get("/admin/users", role="admin", params=params)
        assert r.status_code == 200, r.text
        return [u["username"] for u in r.json()["items"]]

    assert names() == ["admin1", "anna", "bob", "cnew", "reviewer1", "viewer1"]  # no deleted
    assert names(q="SMITH") == ["anna"]  # email, any case
    assert names(q="carla") == ["cnew"]  # display name
    assert names(q="%") == []  # wildcards are literal
    assert names(role="viewer") == ["bob", "viewer1"]
    assert names(status=["active", "invited"]) == ["admin1", "anna", "cnew", "reviewer1", "viewer1"]
    assert names(status="deleted") == ["gone"]
    assert names(sort="username", order="desc")[0] == "viewer1"
    page = api.get("/admin/users", role="admin", params={"offset": 1, "limit": 2}).json()
    assert (page["total"], page["offset"], page["limit"]) == (6, 1, 2)
    assert [u["username"] for u in page["items"]] == ["anna", "bob"]


@pytest.mark.parametrize(
    "params",
    [{"limit": 101}, {"limit": 0}, {"role": "owner"}, {"status": "gone"}, {"sort": "password"}],
)
def test_bad_list_parameters_are_422(api, params):
    assert_error(api.get("/admin/users", role="admin", params=params), 422, "invalid_request")


def test_a_user_shows_lock_state_and_invite_expiry(api):
    target = _add_user(api, "target")
    with api.db.engine.begin() as conn:
        update_user(
            conn, target["id"], failed_attempts=10, locked_until=utcnow() + timedelta(minutes=5)
        )
    body = api.get(f"/admin/users/{target['id']}", role="admin").json()
    assert (body["failed_attempts"], body["locked"], body["invite_expires_at"]) == (10, True, None)
    invited = _invite(api).json()["user"]
    body = api.get(f"/admin/users/{invited['id']}", role="admin").json()
    assert body["status"] == "invited" and body["locked"] is False
    assert body["invite_expires_at"] == invited["invite_expires_at"] is not None


# --- invite --------------------------------------------------------------------------------


def test_invite_creates_an_invited_user_a_hashed_token_and_an_email(api):
    r = _invite(api)
    assert r.status_code == 201, r.text
    assert r.headers["cache-control"] == "private, no-store"
    body = r.json()
    user = body["user"]
    assert (user["username"], user["role"], user["status"]) == ("cnew", "reviewer", "invited")
    assert user["created_by"] == api.users["admin"]["id"]
    assert body["invite_url"].startswith(f"{BASE}/invite#t=")
    assert body["reset_url"] is None and body["email_sent"] is True
    (token,) = _tokens(api, user["id"], "invite")
    assert token["token_hash"] == hash_token(_token_of(body["invite_url"]))
    assert timedelta(hours=71, minutes=59) < token["expires_at"] - utcnow() <= timedelta(hours=72)
    (mail,) = _outbox(api)
    assert mail["to"] == "carla@example.org" and body["invite_url"] in mail["text"]
    assert "Test Admin" in mail["text"]  # who invited
    assert _row(api, user["id"])["password_hash"] is None
    (event,) = _audit(api, action="user.invited")
    assert event["details"] == {"role": "reviewer", "ttl_hours": 72}
    assert (event["actor_username"], event["target_id"], event["target_label"]) == (
        "admin1",
        user["id"],
        "cnew",
    )


def test_invite_without_email_delivery_still_returns_the_link(tmp_path):
    api = make_api(tmp_path, email_mode="off")
    body = _invite(api).json()
    assert body["email_sent"] is False and "#t=" in body["invite_url"]


def test_a_broken_email_setting_never_fails_the_invite(tmp_path, caplog):
    api = make_api(tmp_path, email_mode="resend")  # no key: config error
    r = _invite(api)
    assert r.status_code == 201 and r.json()["email_sent"] is False
    assert "carla@example.org" not in caplog.text and "#t=" not in caplog.text


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"username": "CNEW", "email": "other@example.org"}, "username_taken"),
        ({"username": "other", "email": "CARLA@example.org"}, "email_taken"),
    ],
)
def test_taken_username_or_email_is_409(api, change, code):
    _invite(api)
    assert_error(_invite(api, {**CARLA, **change}), 409, code)


@pytest.mark.parametrize(
    "change",
    [
        {"username": "has space"},
        {"username": ""},
        {"email": "not-an-email"},
        {"display_name": ""},
        {"role": "owner"},
        {"password": "chosen-by-admin-0123"},  # an admin never sets a password
    ],
)
def test_invalid_invite_bodies_are_422(api, change):
    assert_error(_invite(api, {**CARLA, **change}), 422, "invalid_request")
    assert _audit(api, action="user.invited") == []


def test_resend_invite_makes_older_links_stop_working(api):
    first = _invite(api).json()
    r = api.post(f"/admin/users/{first['user']['id']}/invite", role="admin")
    assert r.status_code == 200 and r.headers["cache-control"] == "private, no-store"
    second = r.json()
    assert second["invite_url"] != first["invite_url"]
    (token,) = _tokens(api, first["user"]["id"], "invite")
    assert token["token_hash"] == hash_token(_token_of(second["invite_url"]))
    assert len(_outbox(api)) == 2
    assert _audit(api, action="user.invite_resent")[0]["details"] == {"ttl_hours": 72}


# --- status moves -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "action"),
    [
        ("active", "invite"),
        ("disabled", "invite"),
        ("invited", "disable"),
        ("disabled", "disable"),
        ("active", "enable"),
        ("invited", "enable"),
        ("invited", "password-reset"),
        ("disabled", "password-reset"),
        ("deleted", "invite"),
        ("deleted", "disable"),
        ("deleted", "enable"),
        ("deleted", "unlock"),
        ("deleted", "password-reset"),
        ("deleted", "sign-out"),
    ],
)
def test_moves_the_guide_does_not_allow_are_409(api, status, action):
    target = _add_user(api, "target", status=status)
    before = _row(api, target["id"])
    assert_error(
        api.post(f"/admin/users/{target['id']}/{action}", role="admin"), 409, "invalid_state"
    )
    assert _row(api, target["id"]) == before
    assert _audit(api) == []


def test_a_deleted_user_cannot_get_a_role_or_be_deleted_again(api):
    target = _add_user(api, "target", status="deleted")
    r = api.post(f"/admin/users/{target['id']}/role", role="admin", json={"role": "admin"})
    assert_error(r, 409, "invalid_state")
    r = api.post(
        f"/admin/users/{target['id']}/delete", role="admin", json={"confirm_username": "target"}
    )
    assert_error(r, 409, "invalid_state")


def test_disable_and_enable(api):
    target = _add_user(api, "target")
    r = api.post(f"/admin/users/{target['id']}/disable", role="admin")
    assert r.json()["status"] == "disabled"
    r = api.post(f"/admin/users/{target['id']}/enable", role="admin")
    assert r.json()["status"] == "active"
    assert [e["action"] for e in _audit(api)] == ["user.enabled", "user.disabled"]


def test_unlock_clears_failed_attempts_and_the_lock(api):
    target = _add_user(api, "target")
    with api.db.engine.begin() as conn:
        update_user(conn, target["id"], failed_attempts=10, locked_until=utcnow() + timedelta(1))
    body = api.post(f"/admin/users/{target['id']}/unlock", role="admin").json()
    assert (body["failed_attempts"], body["locked_until"], body["locked"]) == (0, None, False)
    assert _audit(api)[0]["action"] == "user.unlocked"


def test_password_reset_returns_the_link_once_and_emails_it(api):
    target = _add_user(api, "target", email="t@example.org")
    first = api.post(f"/admin/users/{target['id']}/password-reset", role="admin")
    r = api.post(f"/admin/users/{target['id']}/password-reset", role="admin")
    assert r.status_code == 200 and r.headers["cache-control"] == "private, no-store"
    body = r.json()
    assert body["reset_url"].startswith(f"{BASE}/reset-password#t=") and body["invite_url"] is None
    assert body["email_sent"] is True
    (token,) = _tokens(api, target["id"], "reset")  # the first link stopped working
    assert token["token_hash"] == hash_token(_token_of(body["reset_url"]))
    assert token["token_hash"] != hash_token(_token_of(first.json()["reset_url"]))
    assert timedelta(minutes=29) < token["expires_at"] - utcnow() <= timedelta(minutes=30)
    assert _outbox(api)[-1]["to"] == "t@example.org"
    assert _audit(api)[0]["details"] == {"ttl_minutes": 30}
    assert _row(api, target["id"])["password_hash"] == target["password_hash"]  # untouched


def test_password_reset_without_an_email_address_still_returns_the_link(api):
    target = _add_user(api, "target")  # imported demo users have no email
    body = api.post(f"/admin/users/{target['id']}/password-reset", role="admin").json()
    assert body["email_sent"] is False and "#t=" in body["reset_url"]


# --- role -----------------------------------------------------------------------------------


def test_role_change_records_from_and_to(api):
    target = api.users["reviewer"]
    r = api.post(f"/admin/users/{target['id']}/role", role="admin", json={"role": "viewer"})
    assert r.status_code == 200 and r.json()["role"] == "viewer"
    assert _audit(api)[0]["details"] == {"from": "reviewer", "to": "viewer"}


def test_the_same_role_again_changes_nothing(api):
    target = api.users["reviewer"]
    r = api.post(f"/admin/users/{target['id']}/role", role="admin", json={"role": "reviewer"})
    assert r.status_code == 200
    assert _row(api, target["id"])["session_version"] == target["session_version"]
    assert _audit(api) == []


def test_an_admin_can_promote_a_second_admin_and_demote_them_again(api):
    target = api.users["reviewer"]
    for role in ("admin", "reviewer"):
        r = api.post(f"/admin/users/{target['id']}/role", role="admin", json={"role": role})
        assert r.status_code == 200 and r.json()["role"] == role


# --- the rules ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("action", "body"),
    [
        ("role", {"role": "reviewer"}),
        ("disable", None),
        ("delete", {"confirm_username": "admin1"}),
        ("sign-out", None),
    ],
)
def test_an_admin_cannot_act_on_themselves(api, action, body):
    me = api.users["admin"]
    before = _row(api, me["id"])
    r = api.post(f"/admin/users/{me['id']}/{action}", role="admin", json=body)
    assert_error(r, 409, "cannot_change_self")
    assert _row(api, me["id"]) == before
    assert _audit(api) == []


def test_unlock_and_reset_on_yourself_are_fine(api):
    me = api.users["admin"]
    assert api.post(f"/admin/users/{me['id']}/unlock", role="admin").status_code == 200
    assert api.post(f"/admin/users/{me['id']}/password-reset", role="admin").status_code == 200


SOMEONE = SimpleNamespace(id="usr_cli", username="system:test", display_name="Test")


@pytest.mark.parametrize("action", ["demote", "disable", "delete"])
def test_the_last_active_admin_cannot_be_demoted_disabled_or_deleted(api, action):
    admin = api.users["admin"]  # the only active admin; the caller here is not one
    before = _row(api, admin["id"])
    with pytest.raises(AdminError) as e:
        if action == "demote":
            service.change_role(api.db, SOMEONE, admin["id"], "reviewer")
        elif action == "disable":
            service.disable(api.db, SOMEONE, admin["id"])
        else:
            service.delete(api.db, SOMEONE, admin["id"], "admin1")
    assert (e.value.status, e.value.code) == (409, "last_admin")
    assert _row(api, admin["id"]) == before
    assert _audit(api) == []


def test_a_disabled_admin_does_not_count_as_the_other_admin(api):
    other = _add_user(api, "admin2", role="admin", status="disabled")
    with pytest.raises(AdminError) as e:
        service.disable(api.db, SOMEONE, api.users["admin"]["id"])
    assert e.value.code == "last_admin"
    service.delete(api.db, SOMEONE, other["id"], "admin2")  # not active: no rule


def test_with_a_second_active_admin_the_first_can_be_demoted(api):
    _add_user(api, "admin2", role="admin")
    view = service.change_role(api.db, SOMEONE, api.users["admin"]["id"], "viewer")
    assert view["role"] == "viewer"


# --- sessions end -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("action", "body", "bump"),
    [
        ("role", {"role": "viewer"}, 1),
        ("disable", None, 1),
        ("delete", {"confirm_username": "reviewer1"}, 1),
        ("sign-out", None, 1),
        ("unlock", None, 0),
        ("password-reset", None, 0),
    ],
)
def test_session_version_bumps_and_old_sessions_end(api, action, body, bump):
    target = api.users["reviewer"]
    r = api.post(f"/admin/users/{target['id']}/{action}", role="admin", json=body)
    assert r.status_code == 200, r.text
    assert _row(api, target["id"])["session_version"] == target["session_version"] + bump
    old_session = api.get("/cases", role="reviewer")
    if bump:
        assert_error(old_session, 401, "session_revoked")
    else:
        assert old_session.status_code == 200


def test_sign_out_is_recorded_as_a_revoked_session(api):
    target = api.users["viewer"]
    api.post(f"/admin/users/{target['id']}/sign-out", role="admin")
    (event,) = _audit(api)
    assert (event["action"], event["details"]) == ("auth.session_revoked", {"reason": "admin"})


# --- delete ---------------------------------------------------------------------------------


def _approval(api, reviewer: str) -> None:
    case_id = api.new_case()
    with api.db.engine.begin() as conn:
        conn.execute(
            insert(approvals).values(case_id=case_id, decision="approved", reviewer=reviewer)
        )


def test_soft_delete_closes_the_account_and_keeps_the_record(api):
    target = _add_user(api, "target", email="t@example.org", password_hash=hash_password("x" * 20))
    api.post(f"/admin/users/{target['id']}/password-reset", role="admin")
    _approval(api, "target")
    _approval(api, "target")
    _approval(api, "someone-else")
    r = api.post(
        f"/admin/users/{target['id']}/delete", role="admin", json={"confirm_username": "target"}
    )
    assert r.status_code == 200, r.text
    row = _row(api, target["id"])
    assert row["status"] == "deleted" and row["deleted_by"] == api.users["admin"]["id"]
    assert row["deleted_at"] is not None and r.json()["deleted_at"] is not None
    assert (row["password_hash"], row["email"]) == (None, None)
    assert (row["username"], row["display_name"], row["role"]) == ("target", "Target", "reviewer")
    assert _tokens(api, target["id"]) == []
    with api.db.engine.connect() as conn:
        kept = conn.execute(select(approvals).where(approvals.c.reviewer == "target")).all()
    assert len(kept) == 2  # approvals are not touched
    (event,) = _audit(api, action="user.deleted")
    assert event["details"] == {"approvals": 2} and event["target_label"] == "target"
    # hidden from the default list, shown when asked
    assert "target" not in [
        u["username"] for u in api.get("/admin/users", role="admin").json()["items"]
    ]
    # the username is reserved for ever; the email address may be used again
    assert_error(
        _invite(api, {**CARLA, "username": "Target", "email": "new@example.org"}),
        409,
        "username_taken",
    )
    assert _invite(api, {**CARLA, "email": "t@example.org"}).status_code == 201


@pytest.mark.parametrize("typed", ["TARGET", "targe", "target ", "reviewer1"])
def test_delete_needs_the_exact_username_typed(api, typed):
    target = _add_user(api, "target")
    before = _row(api, target["id"])
    r = api.post(
        f"/admin/users/{target['id']}/delete", role="admin", json={"confirm_username": typed}
    )
    assert_error(r, 422, "confirm_mismatch")
    assert _row(api, target["id"]) == before
    assert _audit(api) == []


def test_delete_without_a_confirm_is_422(api):
    target = _add_user(api, "target")
    r = api.post(f"/admin/users/{target['id']}/delete", role="admin", json={})
    assert_error(r, 422, "invalid_request")


# --- audit in the same transaction ------------------------------------------------------------


@pytest.mark.parametrize(
    ("action", "body"),
    [
        ("role", {"role": "viewer"}),
        ("disable", None),
        ("unlock", None),
        ("password-reset", None),
        ("sign-out", None),
        ("delete", {"confirm_username": "reviewer1"}),
    ],
)
def test_a_failed_audit_write_rolls_the_change_back(api, monkeypatch, action, body):
    def broken(*_a, **_k):
        raise RuntimeError("audit down")

    monkeypatch.setattr(service, "record", broken)
    target = api.users["reviewer"]
    before = _row(api, target["id"])
    r = api.post(f"/admin/users/{target['id']}/{action}", role="admin", json=body)
    assert r.status_code == 500
    assert _row(api, target["id"]) == before
    assert _tokens(api, target["id"]) == []
    assert _outbox(api) == []  # nothing is emailed for a change that was not saved


def test_a_failed_audit_write_leaves_no_invited_user(api, monkeypatch):
    monkeypatch.setattr(service, "record", lambda *a, **k: (_ for _ in ()).throw(RuntimeError()))
    assert _invite(api).status_code == 500
    with api.db.engine.connect() as conn:
        assert conn.execute(select(users).where(users.c.username == "cnew")).first() is None
    assert _outbox(api) == []


def test_every_action_writes_exactly_one_row_naming_admin_and_target(api):
    invited = _invite(api).json()["user"]
    api.post(f"/admin/users/{invited['id']}/invite", role="admin")
    t = api.users["reviewer"]["id"]
    api.post(f"/admin/users/{t}/role", role="admin", json={"role": "viewer"})
    for action in ("disable", "enable", "unlock", "password-reset", "sign-out"):
        api.post(f"/admin/users/{t}/{action}", role="admin")
    api.post(f"/admin/users/{t}/delete", role="admin", json={"confirm_username": "reviewer1"})
    events = list(reversed(_audit(api)))
    assert [e["action"] for e in events] == [
        "user.invited",
        "user.invite_resent",
        "user.role_changed",
        "user.disabled",
        "user.enabled",
        "user.unlocked",
        "auth.password_reset_requested",
        "auth.session_revoked",
        "user.deleted",
    ]
    for e in events:
        assert (e["actor_id"], e["actor_username"]) == (api.users["admin"]["id"], "admin1")
        assert e["target_type"] == "user" and e["outcome"] == "success"
    assert {e["target_id"] for e in events[2:]} == {t}


# --- nothing secret leaves ------------------------------------------------------------------


def test_no_response_contains_a_hash_or_token_hash(api):
    with api.db.engine.begin() as conn:
        update_user(conn, api.users["reviewer"]["id"], password_hash=hash_password("y" * 20))
        update_user(conn, api.users["viewer"]["id"], password_hash=BCRYPT_HASH)
    texts = []
    invited = _invite(api)
    texts.append(invited.text)
    uid = invited.json()["user"]["id"]
    texts.append(api.post(f"/admin/users/{uid}/invite", role="admin").text)
    for role in ROLES:
        u = api.users[role]["id"]
        texts.append(api.get(f"/admin/users/{u}", role="admin").text)
        texts.append(api.post(f"/admin/users/{u}/unlock", role="admin").text)
        texts.append(api.post(f"/admin/users/{u}/password-reset", role="admin").text)
    texts.append(api.get("/admin/users", role="admin", params={"limit": 100}).text)
    v = api.users["viewer"]["id"]
    texts.append(api.post(f"/admin/users/{v}/role", role="admin", json={"role": "reviewer"}).text)
    texts.append(api.post(f"/admin/users/{v}/disable", role="admin").text)
    texts.append(
        api.post(
            f"/admin/users/{v}/delete", role="admin", json={"confirm_username": "viewer1"}
        ).text
    )
    with api.db.engine.connect() as conn:
        hashes = [r.token_hash for r in conn.execute(select(auth_tokens.c.token_hash))]
    assert hashes
    blob = "\n".join(texts)
    assert "$argon2" not in blob and "$2b$" not in blob
    assert not any(h in blob for h in hashes)
    assert (
        "password_hash" not in blob and "session_version" not in blob and "token_hash" not in blob
    )


def test_no_audit_row_holds_a_link_or_email_address(api):
    body = _invite(api).json()
    api.post(f"/admin/users/{body['user']['id']}/invite", role="admin")
    with api.db.engine.connect() as conn:
        rows = [dict(r._mapping) for r in conn.execute(select(audit_events))]
    text = json.dumps(rows, default=str)
    assert "#t=" not in text and "carla@example.org" not in text
    assert _token_of(body["invite_url"]) not in text


# --- limits ---------------------------------------------------------------------------------


def test_admin_posts_are_rate_limited(api):
    target = api.users["reviewer"]["id"]
    for _ in range(30):
        assert api.post(f"/admin/users/{target}/unlock", role="admin").status_code == 200
    assert_error(api.post(f"/admin/users/{target}/unlock", role="admin"), 429, "rate_limited")
    assert api.get("/admin/users", role="admin").status_code == 200  # reads are not limited


# --- two admins at once (Postgres) ------------------------------------------------------------


@pytest.fixture
def pg_db():
    url = os.environ.get(POSTGRES_URL_ENV)
    if not url:
        pytest.skip(f"{POSTGRES_URL_ENV} not set")
    db = Database(url)
    db.create_all()

    def clear():
        with db.engine.begin() as conn:
            for table in (audit_events, auth_tokens, user_sessions, users):
                conn.execute(table.delete())

    clear()
    yield db
    clear()
    db.engine.dispose()


def test_two_admins_demoting_each_other_at_once_cannot_both_win(pg_db):
    with pg_db.engine.begin() as conn:
        a = create_user(conn, username="pa", display_name="A", role="admin", status="active")
        b = create_user(conn, username="pb", display_name="B", role="admin", status="active")
    actors = {
        a["id"]: CurrentUser(a["id"], "pa", "A", "admin"),
        b["id"]: CurrentUser(b["id"], "pb", "B", "admin"),
    }
    start = threading.Barrier(2)
    results: dict[str, str] = {}

    def demote(actor_id: str, target_id: str) -> None:
        start.wait()
        try:
            service.change_role(pg_db, actors[actor_id], target_id, "reviewer")
            results[actor_id] = "ok"
        except AdminError as e:
            results[actor_id] = e.code

    threads = [
        threading.Thread(target=demote, args=(a["id"], b["id"])),
        threading.Thread(target=demote, args=(b["id"], a["id"])),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert sorted(results.values()) == ["last_admin", "ok"]
    with pg_db.engine.connect() as conn:
        admins = conn.execute(
            select(users.c.id).where(users.c.role == "admin", users.c.status == "active")
        ).all()
    assert len(admins) == 1
