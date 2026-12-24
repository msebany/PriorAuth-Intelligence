"""POST /internal/auth/invite/check and /invite/accept (Reviewer Accounts Guide ch. 6, ACC-11).

What matters: one answer for every unusable link (unknown, used, expired, another purpose,
replaced by a resend, user no longer invited); a weak password changes nothing and keeps the
link usable; accept is single use even when two requests race; the person is not signed in;
the token and password appear in no response, log record or audit row.
"""

from __future__ import annotations

import logging
import os
import threading
from datetime import timedelta

import pytest
from sqlalchemy import select, update

from priorauth.accounts.passwords import verify_password
from priorauth.accounts.tokens import hash_token, new_token
from priorauth.api.errors import ApiError
from priorauth.api.routes import internal_auth
from priorauth.config import Settings
from priorauth.storage.accounts import (
    add_token,
    audit_events,
    auth_tokens,
    create_user,
    get_user,
    list_audit_events,
    user_sessions,
    users,
    utcnow,
)
from priorauth.storage.db import Database

from .support import KEY, assert_error, make_api

POSTGRES_URL_ENV = "PRIORAUTH_TEST_DATABASE_URL"
BASE = "https://app.example.org"
CHECK = "/internal/auth/invite/check"
ACCEPT = "/internal/auth/invite/accept"
PASSWORD = "violet tractor sundial meadow"  # gitleaks:allow (test password)
CARLA = {
    "username": "cnew",
    "display_name": "Carla New",
    "email": "carla@example.org",
    "role": "reviewer",
}


@pytest.fixture
def api(tmp_path):
    return make_api(tmp_path, email_mode="outbox", app_base_url=BASE)


def invite(api, body: dict | None = None) -> tuple[str, str]:
    """Invite through the admin API; returns (user id, token from the link's fragment)."""
    r = api.post("/admin/users", role="admin", json=body or CARLA)
    assert r.status_code == 201, r.text
    data = r.json()
    return data["user"]["id"], data["invite_url"].split("#t=", 1)[1]


def check(api, token, ip="203.0.113.7"):
    return api.post(CHECK, json={"token": token}, headers={"X-Client-IP": ip})


def accept(api, token, password=PASSWORD, ip="203.0.113.7"):
    body = {"token": token, "password": password}
    return api.post(ACCEPT, json=body, headers={"X-Client-IP": ip})


def row(api, user_id):
    with api.db.engine.connect() as conn:
        return get_user(conn, user_id)


def token_row(api, token):
    with api.db.engine.connect() as conn:
        found = conn.execute(
            select(auth_tokens).where(auth_tokens.c.token_hash == hash_token(token))
        ).first()
    return dict(found._mapping) if found else None


def audit(api, action=None):
    with api.db.engine.connect() as conn:
        rows, _ = list_audit_events(conn, action=action, limit=None)
    return rows


def freeze(monkeypatch, at):
    monkeypatch.setattr(internal_auth, "_now", lambda: at)


def assert_invalid_token(r) -> str:
    error = assert_error(r, 400, "invalid_token")
    assert error["message"] == internal_auth.INVALID_TOKEN
    return r.text


# --- check ------------------------------------------------------------------------------


def test_check_returns_the_username_and_name_and_changes_nothing(api):
    user_id, token = invite(api)
    r = check(api, token)
    assert r.status_code == 200, r.text
    assert r.json() == {"username": "cnew", "display_name": "Carla New"}
    assert row(api, user_id)["status"] == "invited"
    assert token_row(api, token)["used_at"] is None
    assert check(api, token).status_code == 200  # checking again is fine


def test_every_unusable_link_gets_byte_identical_bodies(api, monkeypatch):
    _, used = invite(api)
    assert accept(api, used).status_code == 204
    _, expired = invite(api, {**CARLA, "username": "exp", "email": "exp@example.org"})
    old_id, replaced = invite(api, {**CARLA, "username": "old", "email": "old@example.org"})
    assert api.post(f"/admin/users/{old_id}/invite", role="admin").status_code == 200
    gone_id, gone = invite(api, {**CARLA, "username": "gone", "email": "gone@example.org"})
    with api.db.engine.begin() as conn:  # an invited user disabled behind the link's back
        conn.execute(update(users).where(users.c.id == gone_id).values(status="disabled"))
    reset = api.post(f"/admin/users/{api.users['reviewer']['id']}/password-reset", role="admin")
    reset_token = reset.json()["reset_url"].split("#t=", 1)[1]

    bodies = {assert_invalid_token(check(api, t)) for t in (used, replaced, gone, reset_token)}
    bodies |= {assert_invalid_token(check(api, t)) for t in ("", "not-a-token", "x" * 43)}
    freeze(monkeypatch, utcnow() + timedelta(hours=72, seconds=1))
    bodies.add(assert_invalid_token(check(api, expired)))
    assert len(bodies) == 1


def test_a_link_still_works_just_before_it_expires(api, monkeypatch):
    _, token = invite(api)
    freeze(monkeypatch, utcnow() + timedelta(hours=71, minutes=59))
    assert check(api, token).status_code == 200
    assert accept(api, token).status_code == 204


# --- accept -----------------------------------------------------------------------------


def test_accept_activates_the_user_and_uses_the_token(api):
    user_id, token = invite(api)
    before = utcnow()
    r = accept(api, token)
    assert r.status_code == 204 and r.content == b""
    assert "set-cookie" not in r.headers  # never signs the person in
    user = row(api, user_id)
    assert user["status"] == "active"
    assert user["password_changed_at"] >= before
    assert user["session_version"] == 1
    assert verify_password(user["password_hash"], PASSWORD) == (True, False)
    assert token_row(api, token)["used_at"] is not None
    (event,) = audit(api, "user.invite_accepted")
    assert event["actor_id"] == user_id and event["actor_username"] == "cnew"
    assert event["target_id"] == user_id and event["outcome"] == "success"
    assert event["ip"] == "203.0.113.7" and event["details"] == {}


def test_the_new_password_signs_in(api):
    _, token = invite(api)
    assert accept(api, token).status_code == 204
    r = api.post("/internal/auth/login", json={"username": "cnew", "password": PASSWORD})
    assert r.status_code == 200, r.text
    assert r.json()["role"] == "reviewer"


def test_a_link_works_only_once(api):
    user_id, token = invite(api)
    assert accept(api, token).status_code == 204
    first_hash = row(api, user_id)["password_hash"]
    assert_invalid_token(accept(api, token, "another long sundial meadow phrase"))
    assert row(api, user_id)["password_hash"] == first_hash
    assert len(audit(api, "user.invite_accepted")) == 1


def test_expired_reset_and_replaced_links_cannot_be_accepted(api, monkeypatch):
    old_id, replaced = invite(api)
    assert api.post(f"/admin/users/{old_id}/invite", role="admin").status_code == 200
    assert_invalid_token(accept(api, replaced))
    reset = api.post(f"/admin/users/{api.users['reviewer']['id']}/password-reset", role="admin")
    assert_invalid_token(accept(api, reset.json()["reset_url"].split("#t=", 1)[1]))
    _, expired = invite(api, {**CARLA, "username": "exp", "email": "exp@example.org"})
    freeze(monkeypatch, utcnow() + timedelta(hours=73))
    assert_invalid_token(accept(api, expired))
    assert row(api, old_id)["status"] == "invited"
    assert audit(api, "user.invite_accepted") == []


@pytest.mark.parametrize(
    ("password", "reason"),
    [
        ("a" * 14, "too_short"),
        ("x" * 129, "too_long"),
        ("my handle is cnew forever ok", "contains_username"),
        ("carla likes long walks home", "contains_name"),
        ("passwordpassword123", "common"),
    ],
)
def test_a_weak_password_is_422_with_the_rule_and_keeps_the_link(api, password, reason):
    user_id, token = invite(api)
    r = accept(api, token, password)
    assert r.status_code == 422, r.text
    error = r.json()["error"]
    assert error["code"] == "weak_password" and error["reason"] == reason
    assert error["message"] == internal_auth.WEAK_PASSWORD[reason]
    assert password not in r.text
    assert row(api, user_id)["status"] == "invited"
    assert row(api, user_id)["password_hash"] is None
    assert token_row(api, token)["used_at"] is None
    assert accept(api, token).status_code == 204  # the same link still works


def test_password_and_token_size_limits_are_validation_errors(api):
    _, token = invite(api)
    assert_error(accept(api, token, ""), 422, "invalid_request")
    assert_error(accept(api, token, "y" * 513), 422, "invalid_request")
    assert_error(check(api, "t" * 257), 422, "invalid_request")
    assert accept(api, token).status_code == 204


def test_a_parallel_accept_that_wins_first_makes_this_one_fail(api, monkeypatch):
    """The other request marks the token used while this one is hashing: this one's guarded
    update changes no row, the whole transaction rolls back, and it gets invalid_token."""
    user_id, token = invite(api)
    real_hash = internal_auth.hash_password

    def hash_while_another_wins(password):
        with api.db.engine.begin() as conn:
            conn.execute(
                update(auth_tokens)
                .where(auth_tokens.c.token_hash == hash_token(token))
                .values(used_at=utcnow())
            )
        return real_hash(password)

    monkeypatch.setattr(internal_auth, "hash_password", hash_while_another_wins)
    assert_invalid_token(accept(api, token))
    assert row(api, user_id)["status"] == "invited"
    assert row(api, user_id)["password_hash"] is None
    assert audit(api, "user.invite_accepted") == []


def test_a_user_changed_meanwhile_rolls_back_the_token(api, monkeypatch):
    user_id, token = invite(api)
    real_hash = internal_auth.hash_password

    def hash_while_admin_deletes(password):
        with api.db.engine.begin() as conn:
            conn.execute(update(users).where(users.c.id == user_id).values(status="deleted"))
        return real_hash(password)

    monkeypatch.setattr(internal_auth, "hash_password", hash_while_admin_deletes)
    assert_invalid_token(accept(api, token))
    assert token_row(api, token)["used_at"] is None  # rolled back with the failed activation
    assert row(api, user_id)["password_hash"] is None


# --- rate limit, API key, secrets -------------------------------------------------------


@pytest.mark.parametrize("call", [check, accept])
def test_rate_limit_is_ten_a_minute_per_client_address(api, call):
    for _ in range(10):
        assert call(api, "unknown-token", ip="198.51.100.1").status_code == 400
    assert_error(call(api, "unknown-token", ip="198.51.100.1"), 429, "rate_limited")
    assert call(api, "unknown-token", ip="198.51.100.2").status_code == 400


@pytest.mark.parametrize("path", [CHECK, ACCEPT])
def test_the_api_key_is_required(api, path):
    assert_error(api.post(path, json={}, key=None), 401, "missing_api_key")
    assert_error(api.post(path, json={}, key="wrong-key"), 401, "invalid_api_key")


def test_no_identity_headers_are_needed(api):
    _, token = invite(api)
    assert api.post(CHECK, json={"token": token}, key=KEY).status_code == 200


def test_no_token_or_password_in_any_response_log_record_or_audit_row(api, caplog):
    _, token = invite(api)
    caplog.set_level(logging.DEBUG)
    weak = "carla likes long walks home"
    responses = [
        check(api, token),
        accept(api, token, weak),
        accept(api, token),
        accept(api, token),
        check(api, token),
    ]
    assert [r.status_code for r in responses] == [200, 422, 204, 400, 400]
    logged = "\n".join(r.getMessage() for r in caplog.records)
    stored = repr(audit(api))
    with api.db.engine.connect() as conn:
        stored += repr([dict(r._mapping) for r in conn.execute(select(auth_tokens))])
    for secret in (token, PASSWORD, weak):
        for r in responses:
            assert secret not in r.text
        assert secret not in logged
        assert secret not in stored


# --- two accepts at once (Postgres) -----------------------------------------------------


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


def test_two_accepts_at_once_cannot_both_win(pg_db):
    token, token_hash = new_token()
    with pg_db.engine.begin() as conn:
        user = create_user(
            conn, username="race", display_name="Race Case", role="reviewer", status="invited"
        )
        add_token(
            conn,
            user_id=user["id"],
            purpose="invite",
            token_hash=token_hash,
            expires_at=utcnow() + timedelta(hours=1),
        )
    settings = Settings(_env_file=None)
    start = threading.Barrier(2)
    results: list[str] = []

    def go(password: str) -> None:
        start.wait()
        try:
            internal_auth._accept_invite(pg_db, settings, None, token, password)
            results.append("ok")
        except ApiError as e:
            results.append(e.code)

    threads = [
        threading.Thread(target=go, args=(p,))
        for p in ("violet tractor sundial meadow", "amber lantern quarry orchard")
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert sorted(results) == ["invalid_token", "ok"]
    with pg_db.engine.connect() as conn:
        accepted = conn.execute(
            select(audit_events).where(audit_events.c.action == "user.invite_accepted")
        ).all()
        assert get_user(conn, user["id"])["status"] == "active"
    assert len(accepted) == 1
