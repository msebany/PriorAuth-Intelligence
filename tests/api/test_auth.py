"""X-API-Key on every route but /health, CORS only for ALLOWED_ORIGINS, one error shape,
and /docs + /openapi.json listing every endpoint."""

import pytest

from .support import KEY, ORIGIN, assert_error, make_api

PROTECTED = [
    ("POST", "/cases"),
    ("GET", "/cases"),
    ("GET", "/cases/case_x"),
    ("POST", "/cases/case_x/runs"),
    ("GET", "/cases/case_x/status"),
    ("POST", "/cases/case_x/approval"),
    ("POST", "/cases/case_x/chat"),
    ("GET", "/cases/case_x/documents/1"),
    ("GET", "/cases/case_x/injection-flags"),
    ("GET", "/cases/case_x/packet"),
    ("GET", "/cases/case_x/packet.pdf"),
    ("POST", "/cases/case_x/feedback"),
    ("GET", "/evaluation/summary"),
]


@pytest.mark.parametrize(("method", "path"), PROTECTED)
def test_missing_api_key_is_401(api, method, path):
    assert_error(api.request(method, path, key=None, json={}), 401, "missing_api_key")


@pytest.mark.parametrize(("method", "path"), PROTECTED)
def test_wrong_api_key_is_401(api, method, path):
    r = api.request(method, path, key=KEY + "x", json={})
    assert_error(r, 401, "invalid_api_key")
    assert KEY not in r.text


def test_auth_comes_before_body_validation_and_case_lookup(api):
    # No key: 401, not 422 (bad body) or 404 (unknown case): nothing leaks without the key.
    r = api.post("/cases/case_x/approval", key=None, json={"decision": "nope"})
    assert_error(r, 401, "missing_api_key")


def test_without_a_server_key_every_protected_route_is_refused(tmp_path):
    api = make_api(tmp_path)
    api.app.state.settings = api.app.state.settings.model_copy(update={"backend_api_key": None})
    assert_error(api.get("/cases"), 503, "api_key_not_configured")
    assert_error(api.get("/cases", key=""), 503, "api_key_not_configured")
    assert api.get("/health", key=None).status_code == 200


def test_health_needs_no_key(api):
    assert api.get("/health", key=None).status_code == 200


def test_cors_allows_only_the_configured_origin(api):
    ok = api.get("/health", headers={"Origin": ORIGIN})
    assert ok.headers.get("access-control-allow-origin") == ORIGIN
    other = api.get("/health", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in other.headers


def test_cors_preflight(api):
    pre = {"Origin": ORIGIN, "Access-Control-Request-Method": "POST"}
    allowed = api.request(
        "OPTIONS",
        "/cases",
        key=None,
        headers={**pre, "Access-Control-Request-Headers": "x-api-key,content-type"},
    )
    assert allowed.status_code == 200
    assert allowed.headers["access-control-allow-origin"] == ORIGIN
    denied = api.request(
        "OPTIONS", "/cases", key=None, headers={**pre, "Origin": "https://evil.example"}
    )
    assert denied.status_code == 400
    assert "access-control-allow-origin" not in denied.headers
    delete = api.request(
        "OPTIONS", "/cases", key=None, headers={**pre, "Access-Control-Request-Method": "DELETE"}
    )
    assert delete.status_code == 400


def test_unknown_path_and_wrong_method_use_the_error_shape(api):
    assert_error(api.get("/nope"), 404, "not_found")
    assert_error(api.request("DELETE", "/cases"), 405, "method_not_allowed")


def test_docs_and_openapi_list_every_endpoint(api):
    assert api.get("/docs", key=None).status_code == 200
    paths = api.get("/openapi.json", key=None).json()["paths"]
    expected = {
        ("get", "/health"),
        ("get", "/cases"),
        ("post", "/cases"),
        ("get", "/cases/kpis"),
        ("get", "/cases/{case_id}"),
        ("post", "/cases/{case_id}/runs"),
        ("get", "/cases/{case_id}/status"),
        ("post", "/cases/{case_id}/approval"),
        ("post", "/cases/{case_id}/chat"),
        ("get", "/cases/{case_id}/documents/{doc_id}"),
        ("get", "/cases/{case_id}/documents/{doc_id}/text"),
        ("get", "/cases/{case_id}/injection-flags"),
        ("get", "/cases/{case_id}/packet"),
        ("get", "/cases/{case_id}/packet.pdf"),
        ("post", "/cases/{case_id}/feedback"),
        ("get", "/evaluation/summary"),
        ("get", "/admin/audit"),
        ("get", "/admin/audit.csv"),
        ("get", "/admin/users"),
        ("get", "/admin/users/{user_id}"),
        ("post", "/admin/users"),
        ("post", "/admin/users/{user_id}/invite"),
        ("post", "/admin/users/{user_id}/role"),
        ("post", "/admin/users/{user_id}/disable"),
        ("post", "/admin/users/{user_id}/enable"),
        ("post", "/admin/users/{user_id}/unlock"),
        ("post", "/admin/users/{user_id}/password-reset"),
        ("post", "/admin/users/{user_id}/sign-out"),
        ("post", "/admin/users/{user_id}/delete"),
        ("get", "/me"),
        ("post", "/me/profile"),
        ("post", "/me/password"),
        ("post", "/me/sign-out-everywhere"),
        ("get", "/me/sessions"),
        ("post", "/me/sessions/{session_id}/revoke"),
        ("post", "/internal/auth/login"),
        ("post", "/internal/auth/session"),
        ("post", "/internal/auth/invite/check"),
        ("post", "/internal/auth/invite/accept"),
        ("post", "/internal/auth/password/forgot"),
        ("post", "/internal/auth/password/reset/check"),
        ("post", "/internal/auth/password/reset"),
    }
    assert {(m, p) for p, ops in paths.items() for m in ops} == expected
    # The key is a documented security scheme, so /docs has an Authorize button.
    schemes = api.get("/openapi.json", key=None).json()["components"]["securitySchemes"]
    assert any(s.get("name") == "X-API-Key" for s in schemes.values())


def test_no_route_sends_anything_to_a_payer(api):
    paths = api.get("/openapi.json", key=None).json()["paths"]
    assert not any("submit" in p or "payer" in p for p in paths)
