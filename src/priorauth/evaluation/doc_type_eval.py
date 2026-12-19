"""Held-out check of the shipped document-type classifier, into reports/doc_type_holdout.json.

    python -m priorauth.evaluation.doc_type_eval [--seed 3] [--work .cache/train] [--out reports]

Why not train_classifier: it retrains and overwrites src/priorauth/intake/models/doc_type.joblib,
and the number that matters for the report is the accuracy of the model that ships. This scores
that file, through intake's own classify() (so the "other" cut-off counts), on every document
of a generator seed it was not trained on (default 3; the training seeds are 1 and 2). Never seed
2026: those are the evaluation cases, whose page types are scored by intake_eval instead.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any

from priorauth.intake.classify import MODEL_PATH, classify
from priorauth.intake.text import read_document
from priorauth.intake.train_classifier import render_seed
from priorauth.schemas import GoldCase


def evaluate(cases_dir: Path, seed: int, model=None) -> dict[str, Any]:
    """Score every documents/ file of the rendered cases in cases_dir."""
    right = total = 0
    by_type: dict[str, list[int]] = {}
    errors: Counter[tuple[str, str]] = Counter()
    for case_dir in sorted(cases_dir.glob("case_*")):
        gold = GoldCase.model_validate_json((case_dir / "gold.json").read_text("utf-8"))
        for name, expected in gold.document_types.items():
            path = case_dir / "documents" / name
            if not path.exists():  # a "missing documents" case leaves some out
                continue
            got, _ = classify(read_document(path), model=model)
            ok = got is expected
            right += ok
            total += 1
            by_type.setdefault(expected.value, [0, 0])
            by_type[expected.value][0] += ok
            by_type[expected.value][1] += 1
            if not ok:
                errors[(expected.value, got.value)] += 1
    return {
        "summary": {
            "seed": seed,
            "documents": total,
            "correct": right,
            "accuracy": round(right / total, 4) if total else None,
            "model": MODEL_PATH.name,
        },
        "by_type": {
            t: {"n": n, "accuracy": round(ok / n, 4)} for t, (ok, n) in sorted(by_type.items())
        },
        "errors": [{"expected": e, "got": g, "count": n} for (e, g), n in errors.most_common()],
    }


def main(argv: list[str] | None = None) -> dict[str, Any]:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--seed", type=int, default=3, help="a seed the model was not trained on")
    ap.add_argument("--work", type=Path, default=Path(".cache/train"))
    ap.add_argument("--out", type=Path, default=Path("reports"))
    args = ap.parse_args(argv)

    payload = evaluate(render_seed(args.seed, args.work), args.seed)
    s = payload["summary"]
    print(f"doc type, held-out seed {s['seed']}: {s['correct']}/{s['documents']} = {s['accuracy']}")
    for e in payload["errors"]:
        print(f"  {e['expected']} -> {e['got']}: {e['count']}")
    args.out.mkdir(parents=True, exist_ok=True)
    out = args.out / "doc_type_holdout.json"
    out.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {out}")
    return payload


if __name__ == "__main__":
    main()
