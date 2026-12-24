"""POST /internal/auth/login and /internal/auth/session (Reviewer Accounts Guide ch. 2 and 7).

What matters: one identical answer for every sign-in failure (no user enumeration), the
lockout, rehash on login, the per-address rate limit, and no password in any response, log
record or audit row.
"""

from __future__ import annotations

import logging
import re
from datetime import timedelta

import bcrypt
import pytest

from priorauth.accounts.passwords import hash_password
from priorauth.api.routes import internal_auth
from priorauth.storage.accounts import (
    create_user,
    get_user,
    list_audit_events,
    update_user,
    utcnow,
)

from .support import KEY, assert_error, make_api

PASSWORD = "correct horse battery staple"  # gitleaks:allow (test password)
WRONG = "wrong horse battery staple"
LOGIN = "/internal/auth/login"
SESSION = "/internal/auth/session"


@pytest.fixture
def api(tmp_path):
    return make_api(tmp_path)


def add_user(api, username, *, status="active", password_hash="argon2", role="reviewer"):
    if password_hash == "argon2":
        password_hash = hash_password(PASSWORD)
    with api.db.engine.begin() as conn:
        return create_user(
            conn,
            username=username,
            display_name=f"Name of {username}",
            role=role,
            status=status,
            password_hash=password_hash,
        )


def user_row(api, user_id):
    with api.db.engine.connect() as conn:
        return get_user(conn, user_id)


def audit(api, action=None):
    with api.db.engine.connect() as conn:
        rows, _ = list_audit_events(conn, action=action, limit=None)
    return rows


def login(api, username, password, ip="203.0.113.7", **kw):
    return api.post(
        LOGIN, json={"username": username, "password": password}, headers={"X-Client-IP": ip}, **kw
    )


def fail_from_many_addresses(api, username, times):
    """Wrong passwords, each from another address: the per-address rate limit never
    interferes, and the lockout is shown to be per account."""
    for i in range(times):
        assert login(api, username, WRONG, ip=f"192.0.2.{i + 1}").status_code == 401


def freeze(monkeypatch, at):
    monkeypatch.setattr(internal_auth, "_now", lambda: at)


# --- success ---------------------------------------------------------------------------


def test_success_returns_the_user_and_resets_the_counters(api):
    user = add_user(api, "Carla.R")
    with api.db.engine.begin() as conn:
        update_user(conn, user["id"], failed_attempts=3)
    r = login(api, "carla.r", PASSWORD)  # any letter case
    assert r.status_code == 200, r.text
    body = r.json()
    assert re.fullmatch(r"ses_[0-9a-f]{32}", body.pop("session_id"))
    assert body == {
        "id": user["id"],
        "username": "Carla.R",
        "display_name": "Name of Carla.R",
        "role": "reviewer",
        "session_version": 1,
    }
    row = user_row(api, user["id"])
    assert row["failed_attempts"] == 0 and row["locked_until"] is None
    assert row["last_login_at"] is not None
    (event,) = audit(api, "auth.login_succeeded")
    assert event["actor_id"] == user["id"] and event["target_id"] == user["id"]
    assert event["outcome"] == "success" and event["ip"] == "203.0.113.7"


def test_a_bcrypt_user_is_rehashed_to_argon2_on_success(api):
    legacy = bcrypt.hashpw(PASSWORD.encode(), bcrypt.gensalt(rounds=4)).decode()
    user = add_user(api, "legacy", password_hash=legacy)
    assert login(api, "legacy", PASSWORD).status_code == 200
    stored = user_row(api, user["id"])["password_hash"]
    assert stored.startswith("$argon2id$")
    assert login(api, "legacy", PASSWORD).status_code == 200  # the new hash works


def test_a_wrong_password_never_rehashes(api):
    legacy = bcrypt.hashpw(PASSWORD.encode(), bcrypt.gensalt(rounds=4)).decode()
    user = add_user(api, "legacy", password_hash=legacy)
    assert login(api, "legacy", WRONG).status_code == 401
    assert user_row(api, user["id"])["password_hash"] == legacy


def test_an_account_disabled_during_the_password_check_does_not_sign_in(api, monkeypatch):
    user = add_user(api, "rita")
    real_verify = internal_auth.verify_password

    def verify_then_disable(stored, password):
        result = real_verify(stored, password)
        with api.db.engine.begin() as conn:  # an admin disables rita meanwhile
            update_user(conn, user["id"], status="disabled")
        return result

    monkeypatch.setattr(internal_auth, "verify_password", verify_then_disable)
    first = login(api, "rita", PASSWORD)
    assert_error(first, 401, "invalid_credentials")
    assert user_row(api, user["id"])["last_login_at"] is None
    assert not audit(api, "auth.login_succeeded")
    (failed,) = audit(api, "auth.login_failed")
    assert failed["details"] == {"reason": "account_changed"}


# --- one answer for every failure ------------------------------------------------------


def test_every_failure_kind_returns_byte_identical_bodies(api, monkeypatch):
    add_user(api, "rita")
    add_user(api, "ivy", status="invited", password_hash=None)
    add_user(api, "dora", status="disabled")
    add_user(api, "del", status="deleted", password_hash=None)
    locked = add_user(api, "lola")
    with api.db.engine.begin() as conn:
        update_user(conn, locked["id"], locked_until=utcnow() + timedelta(minutes=5))

    responses = {
        "unknown username": login(api, "nobody-here", PASSWORD),
        "wrong password": login(api, "rita", WRONG),
        "invited": login(api, "ivy", PASSWORD),
        "disabled, correct password": login(api, "dora", PASSWORD),
        "deleted": login(api, "del", PASSWORD),
        "locked, correct password": login(api, "lola", PASSWORD),
    }
    first = responses["unknown username"]
    error = assert_error(first, 401, "invalid_credentials")
    assert error["message"] == internal_auth.INVALID_CREDENTIALS
    for kind, r in responses.items():
        assert r.status_code == 401, kind
        assert r.content == first.content, kind
        assert dict(r.headers) == dict(first.headers), kind


def test_failures_are_audited_without_the_typed_name_of_unknown_users(api):
    rita = add_user(api, "rita")
    dora = add_user(api, "dora", status="disabled")
    login(api, "ghost-user-7", PASSWORD)
    login(api, "rita", WRONG)
    login(api, "dora", PASSWORD)
    rows = audit(api, "auth.login_failed")
    by_reason = {row["details"]["reason"]: row for row in rows}
    assert set(by_reason) == {"unknown_user", "wrong_password", "not_active"}
    unknown = by_reason["unknown_user"]
    assert unknown["actor_id"] is None and unknown["actor_username"] is None
    assert unknown["target_id"] is None and unknown["target_label"] is None
    assert "ghost-user-7" not in repr(audit(api))
    assert by_reason["wrong_password"]["target_id"] == rita["id"]
    assert by_reason["not_active"]["target_id"] == dora["id"]
    assert all(row["outcome"] == "failure" for row in rows)
    assert not audit(api, "auth.login_succeeded")


# --- lockout ---------------------------------------------------------------------------


def test_lockout_at_ten_and_release_after_fifteen_minutes(api, monkeypatch):
    user = add_user(api, "rita")
    start = utcnow()
    freeze(monkeypatch, start)
    fail_from_many_addresses(api, "rita", 9)
    assert user_row(api, user["id"])["locked_until"] is None
    assert not audit(api, "auth.locked")

    assert login(api, "rita", WRONG).status_code == 401  # the 10th
    row = user_row(api, user["id"])
    assert row["failed_attempts"] == 10
    assert row["locked_until"] == start + timedelta(minutes=15)
    (locked,) = audit(api, "auth.locked")
    assert locked["target_id"] == user["id"] and locked["details"] == {"minutes": 15}

    freeze(monkeypatch, start + timedelta(minutes=14, seconds=59))
    assert login(api, "rita", PASSWORD).status_code == 401  # correct password, still locked
    reasons = [r["details"]["reason"] for r in audit(api, "auth.login_failed")]
    assert reasons[0] == "locked"

    freeze(monkeypatch, start + timedelta(minutes=15))
    assert login(api, "rita", PASSWORD).status_code == 200
    row = user_row(api, user["id"])
    assert row["failed_attempts"] == 0 and row["locked_until"] is None


def test_wrong_password_while_locked_does_not_extend_the_lock(api, monkeypatch):
    user = add_user(api, "rita")
    start = utcnow()
    freeze(monkeypatch, start)
    fail_from_many_addresses(api, "rita", 10)
    freeze(monkeypatch, start + timedelta(minutes=10))
    login(api, "rita", WRONG)
    assert user_row(api, user["id"])["locked_until"] == start + timedelta(minutes=15)


def test_a_new_count_starts_after_a_lock_runs_out(api, monkeypatch):
    user = add_user(api, "rita")
    start = utcnow()
    freeze(monkeypatch, start)
    fail_from_many_addresses(api, "rita", 10)
    freeze(monkeypatch, start + timedelta(minutes=16))
    assert login(api, "rita", WRONG).status_code == 401
    row = user_row(api, user["id"])
    assert row["failed_attempts"] == 1 and row["locked_until"] is None
    assert login(api, "rita", PASSWORD).status_code == 200


def test_lockout_settings_are_used(tmp_path, monkeypatch):
    api = make_api(tmp_path, lockout_threshold=2, lockout_minutes=1)
    user = add_user(api, "rita")
    start = utcnow()
    freeze(monkeypatch, start)
    login(api, "rita", WRONG)
    login(api, "rita", WRONG)
    assert user_row(api, user["id"])["locked_until"] == start + timedelta(minutes=1)


# --- rate limit ------------------------------------------------------------------------


def test_rate_limit_is_ten_a_minute_per_client_address(api):
    for _ in range(10):
        assert login(api, "nobody", WRONG, ip="198.51.100.1").status_code == 401
    assert_error(login(api, "nobody", WRONG, ip="198.51.100.1"), 429, "rate_limited")
    assert login(api, "nobody", WRONG, ip="198.51.100.2").status_code == 401


# --- no password anywhere --------------------------------------------------------------


def test_no_password_in_any_response_log_record_or_audit_row(api, caplog):
    add_user(api, "rita")
    caplog.set_level(logging.DEBUG)
    responses = [
        login(api, "rita", PASSWORD),
        login(api, "rita", WRONG),
        login(api, "ghost-user-7", PASSWORD),
        api.post(LOGIN, json={"username": "rita", "password": "x" * 129}),
        api.post(LOGIN, json={"password": PASSWORD}),
        api.post(LOGIN, json={"username": ["rita"], "password": WRONG}),
    ]
    assert_error(responses[3], 422, "invalid_request")
    assert_error(responses[4], 422, "invalid_request")
    logged = "\n".join(r.getMessage() for r in caplog.records)
    stored = repr(audit(api))
    for secret in (PASSWORD, WRONG, "x" * 129):
        for r in responses:
            assert secret not in r.text
        assert secret not in logged
        assert secret not in stored
    assert "ghost-user-7" not in logged


# --- API key ---------------------------------------------------------------------------


@pytest.mark.parametrize("path", [LOGIN, SESSION])
def test_the_api_key_is_required(api, path):
    assert_error(api.post(path, json={}, key=None), 401, "missing_api_key")
    assert_error(api.post(path, json={}, key="wrong-key"), 401, "invalid_api_key")


def test_no_identity_headers_are_needed(api):
    add_user(api, "rita")
    r = api.post(LOGIN, json={"username": "rita", "password": PASSWORD}, key=KEY)
    assert r.status_code == 200


# --- session re-check ------------------------------------------------------------------


def test_session_returns_the_current_role_and_name(api):
    user = add_user(api, "rita")
    with api.db.engine.begin() as conn:
        update_user(conn, user["id"], role="viewer", display_name="Rita V.")
    r = api.post(SESSION, json={"user_id": user["id"], "session_version": 1})
    assert r.status_code == 200, r.text
    assert r.json() == {"role": "viewer", "display_name": "Rita V.", "username": "rita"}


@pytest.mark.parametrize("change", ["version", "disabled", "deleted", "invited", "unknown"])
def test_session_is_revoked(api, change):
    user = add_user(api, "rita")
    user_id, version = user["id"], 1
    with api.db.engine.begin() as conn:
        if change == "version":
            update_user(conn, user_id, session_version=2)
        elif change == "unknown":
            user_id = "usr_000000000000000000000000"
        else:
            update_user(conn, user_id, status=change)
    r = api.post(SESSION, json={"user_id": user_id, "session_version": version})
    assert_error(r, 401, "session_revoked")


def test_session_bodies_are_identical_for_every_refusal(api):
    user = add_user(api, "rita")
    dora = add_user(api, "dora", status="disabled")
    a = api.post(SESSION, json={"user_id": user["id"], "session_version": 2})
    b = api.post(SESSION, json={"user_id": dora["id"], "session_version": 1})
    c = api.post(SESSION, json={"user_id": "usr_nope", "session_version": 1})
    assert a.content == b.content == c.content
