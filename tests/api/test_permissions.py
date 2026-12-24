"""Who may do what (Reviewer Accounts Guide ch. 3): the route inventory, the permission
matrix, ended sessions, and the AUTH_SOURCE=demo bridge until the switch."""

import logging

import pytest
from fastapi import Depends
from fastapi.routing import APIRoute, iter_route_contexts
from pydantic import SecretStr

from priorauth.api import deps
from priorauth.api.deps import require, require_api_key
from priorauth.api.main import create_app
from priorauth.api.permissions import ROLE_PERMISSIONS
from priorauth.config import Settings
from priorauth.storage.accounts import get_user, list_audit_events, update_user
from priorauth.storage.db import Database

from .support import KEY, ROLES, assert_error, make_api, seed_users

# The guide's permission matrix, copied by hand: the code must match it, not define it.
GUIDE_MATRIX = {
    "cases:read": {"admin", "reviewer", "viewer"},
    "cases:create": {"admin", "reviewer"},
    "runs:start": {"admin", "reviewer"},
    "cases:decide": {"admin", "reviewer"},
    "chat:ask": {"admin", "reviewer"},
    "feedback:send": {"admin", "reviewer"},
    "packet:read": {"admin", "reviewer", "viewer"},
    "evaluation:read": {"admin", "reviewer", "viewer"},
    "account:self": {"admin", "reviewer", "viewer"},
    "users:read": {"admin"},
    "users:manage": {"admin"},
    "audit:read": {"admin"},
}

# Every protected route and the permission the guide gives it.
ROUTE_PERMISSIONS = {
    ("GET", "/cases"): "cases:read",
    ("GET", "/cases/kpis"): "cases:read",
    ("GET", "/cases/{case_id}"): "cases:read",
    ("GET", "/cases/{case_id}/status"): "cases:read",
    ("GET", "/cases/{case_id}/documents/{doc_id}"): "cases:read",
    ("GET", "/cases/{case_id}/documents/{doc_id}/text"): "cases:read",
    ("GET", "/cases/{case_id}/injection-flags"): "cases:read",
    ("POST", "/cases"): "cases:create",
    ("POST", "/cases/{case_id}/runs"): "runs:start",
    ("POST", "/cases/{case_id}/approval"): "cases:decide",
    ("POST", "/cases/{case_id}/chat"): "chat:ask",
    ("POST", "/cases/{case_id}/feedback"): "feedback:send",
    ("GET", "/cases/{case_id}/packet"): "packet:read",
    ("GET", "/cases/{case_id}/packet.pdf"): "packet:read",
    ("GET", "/evaluation/summary"): "evaluation:read",
    ("GET", "/admin/audit"): "audit:read",
    ("GET", "/admin/audit.csv"): "audit:read",
    ("GET", "/admin/users"): "users:read",
    ("GET", "/admin/users/{user_id}"): "users:read",
    ("POST", "/admin/users"): "users:manage",
    ("POST", "/admin/users/{user_id}/invite"): "users:manage",
    ("POST", "/admin/users/{user_id}/role"): "users:manage",
    ("POST", "/admin/users/{user_id}/disable"): "users:manage",
    ("POST", "/admin/users/{user_id}/enable"): "users:manage",
    ("POST", "/admin/users/{user_id}/unlock"): "users:manage",
    ("POST", "/admin/users/{user_id}/password-reset"): "users:manage",
    ("POST", "/admin/users/{user_id}/sign-out"): "users:manage",
    ("POST", "/admin/users/{user_id}/delete"): "users:manage",
    ("GET", "/me"): "account:self",
    ("POST", "/me/profile"): "account:self",
    ("POST", "/me/password"): "account:self",
    ("POST", "/me/sign-out-everywhere"): "account:self",
    ("GET", "/me/sessions"): "account:self",
    ("POST", "/me/sessions/{session_id}/revoke"): "account:self",
}
PUBLIC = {("GET", "/health")}  # plus /internal/auth/* (sign-in, ACC-05): no require()


def _concrete(path: str) -> str:
    return (
        path.replace("{case_id}", "case_x").replace("{doc_id}", "1").replace("{user_id}", "usr_x")
    )


def _route_permissions(dependant) -> list[str]:
    found = []
    for dep in dependant.dependencies:
        permission = getattr(dep.call, "permission", None)
        if permission:
            found.append(permission)
        found += _route_permissions(dep)
    return found


@pytest.fixture
def backend(tmp_path):
    return make_api(tmp_path)


# --- the table and the inventory --------------------------------------------------------


def test_role_permissions_match_the_guide():
    for permission, roles in GUIDE_MATRIX.items():
        assert {r for r in ROLES if permission in ROLE_PERMISSIONS[r]} == roles, permission
    assert set().union(*ROLE_PERMISSIONS.values()) == set(GUIDE_MATRIX)


def test_every_route_but_health_needs_exactly_its_permission(api):
    # iter_route_contexts flattens included routers (FastAPI keeps them nested in app.routes).
    seen = {}
    for ctx in iter_route_contexts(api.app.routes):
        route = ctx.original_route
        if not isinstance(route, APIRoute):
            continue  # /docs, /openapi.json
        for method in ctx.methods:
            key = (method, ctx.path)
            permissions = _route_permissions(route.dependant)
            if key in PUBLIC or ctx.path.startswith("/internal/"):
                assert permissions == [], key
                continue
            assert len(permissions) == 1, f"{key} needs exactly one require(): {permissions}"
            seen[key] = permissions[0]
    assert seen == ROUTE_PERMISSIONS  # a new route without require() fails here
    assert ("GET", "/health") in {
        (m, c.path) for c in iter_route_contexts(api.app.routes) for m in c.methods or ()
    }


def test_unknown_permission_is_a_programming_error():
    with pytest.raises(ValueError):
        require("cases:delete")


# --- the matrix (backend mode) ----------------------------------------------------------


@pytest.mark.parametrize("role", ROLES)
@pytest.mark.parametrize(("method", "path"), sorted(ROUTE_PERMISSIONS))
def test_matrix(backend, role, method, path):
    r = backend.request(method, _concrete(path), role=role, json={})
    if role in GUIDE_MATRIX[ROUTE_PERMISSIONS[(method, path)]]:
        assert r.status_code not in (401, 403), r.text  # 2xx, or 404/409/422 for case_x
    else:
        assert_error(r, 403, "forbidden")
        assert r.json()["error"]["message"] == "Your role does not allow this."


def test_allowed_roles_really_get_data(backend):
    case_id = backend.new_case()
    for role in ROLES:
        assert backend.get("/cases", role=role).status_code == 200
        assert backend.get(f"/cases/{case_id}", role=role).json()["case_id"] == case_id


def test_a_role_header_from_the_browser_changes_nothing(backend):
    r = backend.post(
        "/cases/case_x/approval",
        role="viewer",
        headers={"X-Role": "admin", "X-User-Role": "admin"},
        json={"decision": "approved"},
    )
    assert_error(r, 403, "forbidden")


def test_a_role_change_applies_on_the_next_request(backend):
    assert backend.post("/cases/case_x/chat", role="reviewer", json={}).status_code != 403
    with backend.db.engine.begin() as conn:
        update_user(conn, backend.users["reviewer"]["id"], role="viewer")
    assert_error(backend.post("/cases/case_x/chat", role="reviewer", json={}), 403, "forbidden")


# --- ended sessions ---------------------------------------------------------------------


@pytest.mark.parametrize("status", ["disabled", "deleted", "invited"])
def test_inactive_users_are_signed_out(backend, status):
    with backend.db.engine.begin() as conn:
        update_user(conn, backend.users["reviewer"]["id"], status=status)
    assert_error(backend.get("/cases", role="reviewer"), 401, "session_revoked")


def test_a_raised_session_version_ends_old_sessions(backend):
    user = backend.users["reviewer"]
    with backend.db.engine.begin() as conn:
        update_user(conn, user["id"], session_version=user["session_version"] + 1)
    r = backend.get("/cases", role="reviewer")
    assert_error(r, 401, "session_revoked")
    assert r.json()["error"]["message"] == "Your session has ended. Please sign in again."
    new = {"X-Session-Version": str(user["session_version"] + 1)}
    assert backend.get("/cases", role="reviewer", headers=new).status_code == 200


@pytest.mark.parametrize(
    "headers",
    [
        {"X-Session-Version": "x"},
        {"X-Session-Version": "-1"},
        {"X-Session-Version": ""},
        {"X-User-Id": ""},
        {"X-User-Id": "usr_000000000000000000000000"},
    ],
    ids=["version-not-a-number", "version-negative", "no-version", "no-user-id", "unknown-id"],
)
def test_bad_identity_headers_are_401(backend, headers):
    assert_error(backend.get("/cases", role="viewer", headers=headers), 401, "session_revoked")


def test_no_identity_headers_at_all_is_401(backend):
    assert_error(backend.get("/cases", role=None, reviewer="reviewer1"), 401, "session_revoked")


def test_x_reviewer_must_be_the_users_username(backend):
    r = backend.get("/cases", role="reviewer", reviewer="admin1")
    assert_error(r, 422, "reviewer_required")


def test_the_api_key_still_comes_first(backend):
    assert_error(backend.get("/cases", key=None, role="admin"), 401, "missing_api_key")
    r = backend.post("/cases/case_x/approval", key=None, role="viewer", json={})
    assert_error(r, 401, "missing_api_key")


def test_permission_comes_before_the_case_lookup(backend):
    # A viewer learns nothing about which case ids exist.
    assert_error(backend.post("/cases/nope/approval", role="viewer", json={}), 403, "forbidden")


# --- access.denied audit ----------------------------------------------------------------


def test_a_refusal_is_recorded(backend):
    viewer = backend.users["viewer"]
    r = backend.post(
        "/cases/case_x/approval",
        role="viewer",
        headers={"X-Client-IP": "203.0.113.7", "User-Agent": "test-browser"},
        json={"decision": "approved", "note": "secret note"},
    )
    assert r.status_code == 403
    with backend.db.engine.connect() as conn:
        (row,) = list_audit_events(conn, action="access.denied")[0]
    assert (row["actor_id"], row["actor_username"], row["outcome"]) == (
        viewer["id"],
        "viewer1",
        "denied",
    )
    assert row["details"] == {
        "permission": "cases:decide",
        "method": "POST",
        "path": "/cases/case_x/approval",
    }
    assert (row["ip"], row["user_agent"]) == ("203.0.113.7", "test-browser")
    assert "secret note" not in str(row)


def test_allowed_requests_write_no_denial(backend):
    backend.get("/cases", role="viewer")
    with backend.db.engine.connect() as conn:
        assert list_audit_events(conn)[1] == 0


def test_an_audit_failure_never_changes_the_answer(backend, monkeypatch, caplog):
    def broken(*args, **kwargs):
        raise RuntimeError("database is down")

    monkeypatch.setattr(deps, "record", broken)
    caplog.set_level(logging.WARNING, logger="priorauth.api.deps")
    assert_error(backend.post("/cases/case_x/chat", role="viewer", json={}), 403, "forbidden")
    assert "RuntimeError" in caplog.text and "database is down" not in caplog.text


# --- no demo sign-in since ACC-17 -------------------------------------------------------


def _add_probe(api, permission: str) -> None:
    api.app.add_api_route(
        "/probe",
        lambda: {"ok": True},
        dependencies=[Depends(require_api_key), Depends(require(permission))],
    )


def test_a_name_alone_no_longer_gets_in(api):
    # The demo sign-in trusted X-Reviewer alone; now it is refused like any missing session,
    # for reads too, and nothing is recorded as that name.
    assert_error(api.get("/cases", role=None, reviewer="Dana Reviewer"), 401, "session_revoked")
    assert_error(api.get("/cases", role=None), 401, "session_revoked")
    with api.db.engine.connect() as conn:
        assert list_audit_events(conn, actor="Dana Reviewer")[0] == []


def test_a_name_alone_cannot_reach_admin_permissions(api):
    _add_probe(api, "users:read")
    assert_error(api.get("/probe", role=None, reviewer="Dana Reviewer"), 401, "session_revoked")


def test_backend_mode_lets_an_admin_through_the_probe(backend):
    _add_probe(backend, "users:read")
    assert backend.get("/probe", role="admin").json() == {"ok": True}
    assert_error(backend.get("/probe", role="reviewer"), 403, "forbidden")


def test_a_leftover_auth_source_variable_changes_nothing(tmp_path, monkeypatch):
    # AUTH_SOURCE may still be set in a deployment after ACC-17: it is ignored, and
    # "demo" never brings the X-Reviewer-only sign-in back.
    monkeypatch.setenv("AUTH_SOURCE", "demo")
    assert not hasattr(Settings(_env_file=None), "auth_source")
    api = make_api(tmp_path)
    assert_error(api.get("/cases", role=None, reviewer="Dana Reviewer"), 401, "session_revoked")
    assert api.get("/cases").status_code == 200  # a signed-in user still works


# --- which database ---------------------------------------------------------------------


def test_read_routes_look_up_users_without_building_the_graph(tmp_path, monkeypatch):
    monkeypatch.setattr(deps, "build_runtime", lambda s: pytest.fail("graph built"))
    url = f"sqlite:///{(tmp_path / 'meta.db').as_posix()}"
    db = Database(url)
    db.create_all()
    users = seed_users(db)
    db.engine.dispose()
    settings = Settings(_env_file=None, backend_api_key=KEY, database_url=SecretStr(url))
    app = create_app(settings)
    api = make_api(tmp_path)  # only for its request helper
    api.app, api.runtime, api.users = app, None, users
    r = api.get("/evaluation/summary", role="viewer")
    assert r.status_code not in (401, 403, 503), r.text
    assert app.state.runtime is None and app.state.accounts_db is not None
    app.state.accounts_db.engine.dispose()


def test_without_a_database_is_503(tmp_path, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    settings = Settings(_env_file=None, backend_api_key=KEY)
    api = make_api(tmp_path)
    api.app, api.runtime = create_app(settings), None
    api.users = {"viewer": {"id": "usr_x", "session_version": 1, "username": "viewer1"}}
    assert_error(api.get("/evaluation/summary", role="viewer"), 503, "database_not_configured")


def test_the_role_comes_from_the_database_row(backend):
    with backend.db.engine.connect() as conn:
        row = get_user(conn, backend.users["viewer"]["id"])
    assert row["role"] == "viewer"
    assert_error(backend.post("/cases", role="viewer", json={}), 403, "forbidden")
