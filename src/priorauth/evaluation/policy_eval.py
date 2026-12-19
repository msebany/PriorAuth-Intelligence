"""Policy search recall@3, BM25 against hybrid, into reports/policy_recall.json.

    python -m priorauth.evaluation.policy_eval [--out reports]

Why a report file: the Evaluation page and docs/evaluation.md read their numbers from
reports/*.json only, so they never re-run a search (or call Gemini) to show a metric. The
summary's recall_at_3 is the hybrid figure, the one the product uses; when hybrid could not run
(no key, or the embedding request failed and search fell back to BM25) it is the BM25 figure and
"mode" says so. Only the seven fixed criterion queries and the public policy text are embedded;
no case data is involved, so there is no dev or test split.
"""

from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path
from typing import Any

from priorauth.gemini import available, embed_model
from priorauth.policy import search
from priorauth.policy.search import CRITERION_QUERIES, policy_recall_by_criterion


class _FallbackSeen(logging.Handler):
    """Notices search's "embeddings unavailable, using BM25 only" warning."""

    def __init__(self) -> None:
        super().__init__(logging.WARNING)
        self.seen = False

    def emit(self, record: logging.LogRecord) -> None:
        if "embeddings unavailable" in record.getMessage():
            self.seen = True


def _hybrid(client) -> tuple[dict[str, float], dict[str, int]] | None:
    """Per-criterion hybrid recall and token use, or None when search fell back to BM25."""
    watcher = _FallbackSeen()
    search.log.addHandler(watcher)
    try:
        recalls, usage = policy_recall_by_criterion(True, client)
    finally:
        search.log.removeHandler(watcher)
    if watcher.seen:
        return None
    tokens = {"input": usage.input_tokens, "output": usage.output_tokens, "calls": usage.calls}
    return {c.value: r for c, r in recalls.items()}, tokens


def _mean(by_criterion: dict[str, float]) -> float:
    return round(sum(by_criterion.values()) / len(by_criterion), 4)


def evaluate(client=None, *, use_embeddings: bool | None = None) -> dict[str, Any]:
    """The report payload. use_embeddings=None means: hybrid when a key is available."""
    bm25, _ = policy_recall_by_criterion(False)
    bm25_by = {c.value: r for c, r in bm25.items()}
    if use_embeddings is None:
        use_embeddings = client is not None or available()
    hybrid = _hybrid(client) if use_embeddings else None
    summary: dict[str, Any] = {
        "queries": len(CRITERION_QUERIES),
        "k": 3,
        "bm25": _mean(bm25_by),
        "hybrid": None,
        "mode": "bm25",
        "embed_model": None,
        "tokens": {"input": 0, "output": 0, "calls": 0},
    }
    by_criterion = {cid: {"bm25": round(r, 4), "hybrid": None} for cid, r in bm25_by.items()}
    if hybrid is not None:
        hybrid_by, tokens = hybrid
        summary |= {
            "hybrid": _mean(hybrid_by),
            "mode": "hybrid",
            "embed_model": embed_model(),
            "tokens": tokens,
        }
        for cid, r in hybrid_by.items():
            by_criterion[cid]["hybrid"] = round(r, 4)
    summary["recall_at_3"] = summary["hybrid"] if hybrid is not None else summary["bm25"]
    return {"summary": summary, "by_criterion": by_criterion}


def main(argv: list[str] | None = None, *, client=None) -> dict[str, Any]:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=Path("reports"))
    ap.add_argument("--bm25-only", action="store_true", help="skip the hybrid run")
    args = ap.parse_args(argv)

    payload = evaluate(client, use_embeddings=False if args.bm25_only else None)
    s = payload["summary"]
    print(f"policy recall@3: BM25 {s['bm25']}, hybrid {s['hybrid']} (reported: {s['mode']})")
    args.out.mkdir(parents=True, exist_ok=True)
    out = args.out / "policy_recall.json"
    out.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {out}")
    return payload


if __name__ == "__main__":
    main()
