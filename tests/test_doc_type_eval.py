import json
import shutil

import pytest
from conftest import CASE_001

from priorauth.evaluation import doc_type_eval
from priorauth.intake.train_classifier import render_seed
from priorauth.schemas import DocumentType, GoldCase


def test_counts_right_wrong_and_missing(tmp_path, monkeypatch):
    """Every documents/ file is scored once; a file the case lacks is skipped."""
    case = tmp_path / "case_001"
    shutil.copytree(CASE_001 / "documents", case / "documents")
    gold = json.loads((CASE_001 / "gold.json").read_text("utf-8"))
    gold["document_types"]["not_sent.pdf"] = DocumentType.CLINICAL_NOTE.value
    (case / "gold.json").write_text(json.dumps(gold), encoding="utf-8")
    types = GoldCase.model_validate(gold).document_types
    present = [n for n in types if (case / "documents" / n).exists()]
    wrong = present[0]

    monkeypatch.setattr(doc_type_eval, "read_document", lambda path: path.name)
    monkeypatch.setattr(
        doc_type_eval,
        "classify",
        lambda name, model=None: (
            (DocumentType.OTHER if name == wrong else types[name]),
            0.9,
        ),
    )
    payload = doc_type_eval.evaluate(tmp_path, seed=3)

    s = payload["summary"]
    assert s["documents"] == len(present) and s["correct"] == len(present) - 1
    assert s["accuracy"] == round((len(present) - 1) / len(present), 4)
    assert payload["errors"] == [
        {"expected": types[wrong].value, "got": DocumentType.OTHER.value, "count": 1}
    ]
    assert sum(t["n"] for t in payload["by_type"].values()) == len(present)


def test_never_the_evaluation_seed(tmp_path):
    with pytest.raises(ValueError, match="2026"):
        render_seed(2026, tmp_path)
