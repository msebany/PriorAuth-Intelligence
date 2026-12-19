import json

import pytest

pytest.importorskip("rank_bm25")  # agents extra

from fakes import FakeGemini

from priorauth.evaluation.policy_eval import evaluate, main
from priorauth.policy.loader import load_policy
from priorauth.policy.search import CRITERION_QUERIES, policy_recall_at_3
from priorauth.schemas import CriterionId


def _by_criterion(text: str) -> list[float]:
    """Vectors that point each query at its own criterion's clauses."""
    cid = next((c.criterion for c in load_policy() if c.text == text), None)
    if cid is None:
        cid = next(k for k, q in CRITERION_QUERIES.items() if q == text)
    return [1.0 if c is cid else 0.0 for c in CriterionId]


def test_bm25_only_report(tmp_path):
    payload = main(["--out", str(tmp_path), "--bm25-only"])
    written = json.loads((tmp_path / "policy_recall.json").read_text("utf-8"))
    assert written == payload
    s = payload["summary"]
    assert s["mode"] == "bm25" and s["hybrid"] is None
    assert s["recall_at_3"] == s["bm25"] == round(policy_recall_at_3(False), 4)
    assert set(payload["by_criterion"]) == {c.value for c in CRITERION_QUERIES}


def test_hybrid_is_reported_when_embeddings_work():
    payload = evaluate(FakeGemini(vectors=_by_criterion))
    s = payload["summary"]
    assert s["mode"] == "hybrid"
    assert s["recall_at_3"] == s["hybrid"] > s["bm25"]
    assert all(v["hybrid"] is not None for v in payload["by_criterion"].values())


def test_failed_embeddings_report_bm25_not_a_fake_hybrid():
    def broken(_text: str) -> list[float]:
        raise RuntimeError("embedding service down")

    s = evaluate(FakeGemini(vectors=broken))["summary"]
    assert s["mode"] == "bm25" and s["hybrid"] is None
    assert s["recall_at_3"] == s["bm25"]
