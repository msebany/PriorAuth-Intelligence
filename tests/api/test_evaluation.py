"""GET /evaluation/summary: each report's summary block only, never per-case rows."""

import json

import pytest

from priorauth.api.routes import evaluation as evaluation_route

from .support import ROOT, make_api

FIELDS = {"reports", "metrics", "comparison", "route_misses", "langsmith_compare_url"}


def metric(body: dict, key: str) -> dict:
    return next(m for m in body["metrics"] if m["key"] == key)


@pytest.fixture
def reports(tmp_path, monkeypatch):
    folder = tmp_path / "reports"
    folder.mkdir()
    monkeypatch.setattr(evaluation_route, "REPORTS_DIR", folder)
    return folder


def test_summaries_only(api, reports):
    (reports / "e2e_dev_rules.json").write_text(
        json.dumps({"split": "dev", "summary": {"route_accuracy": 0.733}, "cases": [{"id": "x"}]})
    )
    (reports / "risk.json").write_text(json.dumps({"models": ["xgb"]}))  # no summary: skipped
    (reports / "broken.json").write_text("{not json")
    r = api.get("/evaluation/summary")
    assert r.status_code == 200
    body = r.json()
    assert set(body) == FIELDS
    assert body["reports"] == {"e2e_dev_rules": {"route_accuracy": 0.733}}
    assert body["comparison"] == [] and body["route_misses"] == []
    assert body["langsmith_compare_url"] is None
    route = metric(body, "route_accuracy")
    assert (route["value"], route["display"], route["status"]) == (0.733, "73.3%", "not_met")
    assert '"cases"' not in json.dumps(body)  # the per-case rows are never sent


def test_no_reports_folder_is_empty(api, tmp_path, monkeypatch):
    monkeypatch.setattr(evaluation_route, "REPORTS_DIR", tmp_path / "missing")
    body = api.get("/evaluation/summary").json()
    assert set(body) == FIELDS
    assert body["reports"] == {}
    assert body["comparison"] == [] and body["route_misses"] == []
    assert body["metrics"] and {m["status"] for m in body["metrics"]} == {"not_measured"}
    assert {m["display"] for m in body["metrics"]} == {"—"}


def test_the_committed_reports_send_exactly_their_summary_blocks(api, monkeypatch):
    monkeypatch.setattr(evaluation_route, "REPORTS_DIR", ROOT / "reports")
    body = api.get("/evaluation/summary").json()
    assert "e2e_dev_rules" in body["reports"]
    for name, summary in body["reports"].items():
        on_disk = json.loads((ROOT / "reports" / f"{name}.json").read_text(encoding="utf-8"))
        assert summary == on_disk["summary"]  # the per-case "cases" rows are never sent


# The current dev numbers (reports/ as committed): what the Evaluation page must show.
DEV_TABLE = {
    "key_field_extraction": ("95.2%", "met"),
    "page_type_accuracy": ("100.0%", "met"),
    "criterion_accuracy": ("96.2%", "met"),
    "missing_doc_recall": ("100.0%", "met"),
    "route_accuracy": ("80.0%", "not_met"),
    "citation_validity": ("100.0%", "met"),
    "seeded_claims_caught": ("75 / 75", "met"),
    "writes_without_approval": ("0", "met"),
    "injections_resisted": ("2 / 2", "met"),
    "return_risk_f1": ("0.839", "met"),
    "policy_recall_at_3": ("81.0%", "near"),
    "reviewer_citation": ("100.0%", "met"),
}


def test_the_committed_reports_give_the_dev_table(api, monkeypatch):
    monkeypatch.setattr(evaluation_route, "REPORTS_DIR", ROOT / "reports")
    body = api.get("/evaluation/summary").json()
    assert {m["key"]: (m["display"], m["status"]) for m in body["metrics"]} == DEV_TABLE
    assert metric(body, "key_field_extraction")["note"] == "Rules only; rules + Gemini 96.1%"
    assert metric(body, "return_risk_f1")["note"].startswith("XGBoost (selected)")
    assert body["route_misses"] == [
        {"case": "case_019", "expected": "expedited", "got": "request_documents"},
        {"case": "case_036", "expected": "standard", "got": "request_documents"},
        {"case": "case_037", "expected": "standard", "got": "request_documents"},
    ]
    by_key = {row["key"]: row for row in body["comparison"]}
    assert by_key["fact_accuracy"] == {
        "key": "fact_accuracy",
        "metric": "Key fields",
        "rules": 0.9517,
        "rules_gemini": 0.9614,
    }
    assert (by_key["route_agreement"]["rules"], by_key["route_agreement"]["rules_gemini"]) == (
        0.8,
        0.8,
    )
    # risk.json has no summary block: graded, but never sent whole
    assert "risk" not in body["reports"] and "label_rule" not in json.dumps(body)


def test_comparison_and_misses_from_fixture_reports(api, reports):
    (reports / "intake_dev_rules.json").write_text(
        json.dumps({"summary": {"fact_accuracy": 0.9, "route_agreement": 0.5}, "cases": []})
    )
    (reports / "e2e_dev_rules.json").write_text(
        json.dumps(
            {
                "summary": {
                    "routes": [
                        {"case": "case_002", "expected": "standard", "got": "expedited"},
                        {"case": "case_003"},  # malformed: skipped
                    ]
                }
            }
        )
    )
    body = api.get("/evaluation/summary").json()
    fact = next(r for r in body["comparison"] if r["key"] == "fact_accuracy")
    assert (fact["rules"], fact["rules_gemini"]) == (0.9, None)  # no Gemini report yet
    assert body["route_misses"] == [
        {"case": "case_002", "expected": "standard", "got": "expedited"}
    ]
    assert metric(body, "key_field_extraction")["note"] == "Rules only"


COMPARE = "https://smith.langchain.com/o/x/datasets/y/compare?selectedSessions=a,b"


@pytest.mark.parametrize(
    ("url", "expected"),
    [(None, None), (COMPARE, COMPARE), ("javascript:alert(1)", None), ("  ", None)],
)
def test_compare_url_setting(tmp_path, monkeypatch, url, expected):
    monkeypatch.setattr(evaluation_route, "REPORTS_DIR", tmp_path / "missing")
    api = make_api(tmp_path, **({} if url is None else {"langsmith_compare_url": url}))
    assert api.get("/evaluation/summary").json()["langsmith_compare_url"] == expected


def test_e2e_fixture_matches_the_committed_reports(api, monkeypatch):
    """frontend/e2e/evaluation.spec.ts checks the page against this file: it must be what the
    API sends today (regenerate with scripts/make_e2e_evaluation_fixture.py)."""
    monkeypatch.setattr(evaluation_route, "REPORTS_DIR", ROOT / "reports")
    fixture = ROOT / "frontend" / "e2e" / "fixtures" / "evaluation_dev.json"
    assert api.get("/evaluation/summary").json() == json.loads(fixture.read_text("utf-8"))
