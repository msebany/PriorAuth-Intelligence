"""Train the document-type classifier on generator output from seeds other than 2026.

    python -m priorauth.intake.train_classifier [--seeds 1 2] [--holdout 3] [--work .cache/train]

Renders 39 cases per seed (with scans) into --work, reads every file in documents/ the
same way intake does (OCR included), fits on the training seeds, reports accuracy on the
held-out seed, and writes src/priorauth/intake/models/doc_type.joblib.
Labels come from the training cases' own gold.json; that is training data, not evaluation.
"""

from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path

from priorauth.intake.classify import MODEL_PATH, train
from priorauth.intake.text import read_document
from priorauth.schemas import DocumentType, GoldCase

EVAL_SEED = 2026


def render_seed(seed: int, work: Path) -> Path:
    """The folder of generator cases for seed (with scans), rendered once into work."""
    from priorauth.generator.build import build_all

    if seed == EVAL_SEED:
        raise ValueError("seed 2026 builds the evaluation cases; never train on it")
    out = work / f"seed_{seed}"
    if not (out / "BUILD_INFO.json").exists():
        print(f"seed {seed}: rendering cases into {out} ...", flush=True)
        build_all(seed, out, force=True, scan=True)
    return out


def corpus(seed: int, work: Path) -> tuple[list[str], list[DocumentType]]:
    out = render_seed(seed, work)
    texts, labels = [], []
    for case_dir in sorted(out.glob("case_*")):
        gold = GoldCase.model_validate_json((case_dir / "gold.json").read_text("utf-8"))
        for f, t in gold.document_types.items():
            path = case_dir / "documents" / f
            if path.exists():
                texts.append(read_document(path).text)
                labels.append(t)
    print(f"seed {seed}: {len(texts)} documents", flush=True)
    return texts, labels


def main(argv: list[str] | None = None) -> None:
    import joblib

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--seeds", type=int, nargs="+", default=[1, 2])
    ap.add_argument("--holdout", type=int, default=3)
    ap.add_argument("--work", type=Path, default=Path(".cache/train"))
    args = ap.parse_args(argv)

    texts, labels = [], []
    for seed in args.seeds:
        t, lb = corpus(seed, args.work)
        texts += t
        labels += lb
    model = train(texts, labels)

    ho_texts, ho_labels = corpus(args.holdout, args.work)
    pred = [DocumentType(p) for p in model.predict(ho_texts)]
    right = sum(p is y for p, y in zip(pred, ho_labels, strict=True))
    print(f"held-out seed {args.holdout}: {right}/{len(ho_labels)} = {right / len(ho_labels):.3f}")
    errors = Counter((y.value, p.value) for p, y in zip(pred, ho_labels, strict=True) if p is not y)
    for (y, p), n in errors.most_common():
        print(f"  {y} -> {p}: {n}")

    MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(model, MODEL_PATH, compress=3)
    print(f"wrote {MODEL_PATH} ({MODEL_PATH.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
