"""Hybrid policy search over CRHP-RAD-014: BM25 plus Gemini embeddings.

- BM25 over the 24 clause texts is the baseline, and the fallback when there is no key or an
  embedding request fails.
- Hybrid score = mean of the min-max-normalised BM25 score and the min-max-normalised cosine
  similarity between the query and clause embeddings. k=3 clauses per query.
- Clause vectors are looked up under "<embedding model>:<sha256 of the clause texts>", so a
  changed policy or model re-embeds. The model name is the one gemini.embed() uses, read the
  same way. Lookup order:
  1. the committed index policy/embeddings.json (built by `python -m
     priorauth.policy.build_index`, shipped as package data, never written at runtime), so a
     read-only filesystem (Vercel: only /tmp is writable) needs no clause embedding at all;
  2. the runtime cache Settings.cache_dir / "policy_embeddings.json" (under /tmp in
     containers);
  3. a fresh embed request, cached best-effort in 2.; if that fails, BM25 only.
  The index stores float32 vectors as base64 to stay small (~400 KB for 24 x 3072).
  Query vectors are not cached.

Only fixed criterion queries and policy text are embedded; no case document text is sent.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import math
import re
import sys
from array import array
from pathlib import Path

from priorauth.config import get_settings
from priorauth.gemini import Usage, available, embed, embed_model, warn_no_key
from priorauth.policy.loader import load_policy
from priorauth.schemas import CaseState, CriterionId, PolicyClause
from priorauth.tracing import traceable

log = logging.getLogger(__name__)

K = 3
CACHE_FILE = "policy_embeddings.json"
# Pins the cache file when set (tests do); None = Settings.cache_dir / CACHE_FILE.
CACHE_PATH: Path | None = None
# The committed, read-only index (package data). Tests point it elsewhere (conftest).
INDEX_PATH: Path = Path(__file__).with_name("embeddings.json")
INDEX_DTYPE = "float32-le"

CRITERION_QUERIES: dict[CriterionId, str] = {
    CriterionId.C1: "active coverage member eligibility plan dates",
    CriterionId.C2: "complete signed order CPT provider NPI",
    CriterionId.C3: "qualifying diagnosis ICD-10 code",
    CriterionId.C4: "six weeks conservative care physical therapy",
    CriterionId.C5: "red flag exception cauda equina neurologic deficit cancer infection fracture",
    CriterionId.C6: "prior lumbar MRI within 12 months repeat imaging",
    CriterionId.C7: "required documents records attached",
}

_TOKEN = re.compile(r"[a-z0-9]+")


def _tokens(text: str) -> list[str]:
    return _TOKEN.findall(text.lower())


def _bm25_scores(query: str, clauses: tuple[PolicyClause, ...]) -> list[float]:
    from rank_bm25 import BM25Okapi

    return [
        float(x) for x in BM25Okapi([_tokens(c.text) for c in clauses]).get_scores(_tokens(query))
    ]


def _minmax(xs: list[float]) -> list[float]:
    lo, hi = min(xs), max(xs)
    return [0.0] * len(xs) if hi <= lo else [(x - lo) / (hi - lo) for x in xs]


def _cosine(a: list[float], b: list[float]) -> float:
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    return 0.0 if not na or not nb else sum(x * y for x, y in zip(a, b, strict=True)) / (na * nb)


def _embed_model() -> str:
    return embed_model()


def _cache_path() -> Path:
    """The embedding cache file, decided at call time: CACHE_PATH if pinned, else Settings."""
    if CACHE_PATH is not None:
        return CACHE_PATH
    return get_settings().cache_dir / CACHE_FILE


def _cache_key(clauses: tuple[PolicyClause, ...]) -> str:
    digest = hashlib.sha256("\n".join(c.text for c in clauses).encode("utf-8")).hexdigest()
    return f"{_embed_model()}:{digest}"


def encode_vectors(vectors: list[list[float]]) -> str:
    """Base64 of the vectors as little-endian float32, row after row."""
    flat = array("f", (x for v in vectors for x in v))
    if sys.byteorder != "little":
        flat.byteswap()
    return base64.b64encode(flat.tobytes()).decode("ascii")


def decode_vectors(data: str, rows: int, dim: int) -> list[list[float]]:
    """Inverse of encode_vectors; ValueError if the size does not match rows x dim."""
    flat = array("f")
    flat.frombytes(base64.b64decode(data, validate=True))
    if sys.byteorder != "little":
        flat.byteswap()
    if rows <= 0 or dim <= 0 or len(flat) != rows * dim:
        raise ValueError("vector data does not match rows x dim")
    return [flat[i * dim : (i + 1) * dim].tolist() for i in range(rows)]


def index_entry(clauses: tuple[PolicyClause, ...], vectors: list[list[float]]) -> dict:
    """One committed-index entry for these clauses (see build_index)."""
    return {
        "clause_ids": [c.clause_id for c in clauses],
        "dim": len(vectors[0]),
        "dtype": INDEX_DTYPE,
        "vectors": encode_vectors(vectors),
    }


def _index_vectors(key: str, clauses: tuple[PolicyClause, ...]) -> list[list[float]] | None:
    """Clause vectors from the committed index, or None if it has no valid entry for key."""
    try:
        entry = json.loads(INDEX_PATH.read_text(encoding="utf-8")).get(key)
        if not isinstance(entry, dict) or entry.get("dtype") != INDEX_DTYPE:
            return None
        if entry.get("clause_ids") != [c.clause_id for c in clauses]:
            return None
        return decode_vectors(entry["vectors"], len(clauses), int(entry["dim"]))
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as e:
        if not isinstance(e, FileNotFoundError):
            log.warning("ignoring the policy embedding index: %s", type(e).__name__)
        return None


def _read_cache() -> dict:
    try:
        return json.loads(_cache_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _clause_vectors(
    clauses: tuple[PolicyClause, ...], client, usage: Usage
) -> list[list[float]] | None:
    key = _cache_key(clauses)
    vectors = _index_vectors(key, clauses)
    if vectors is not None:
        return vectors
    cache = _read_cache()
    vectors = cache.get(key)
    if isinstance(vectors, list) and len(vectors) == len(clauses):
        return vectors
    vectors, u = embed([c.text for c in clauses], client=client)
    usage.add(u)
    if vectors is None:
        return None
    cache[key] = vectors
    try:
        path = _cache_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(cache), encoding="utf-8")
    except OSError as e:  # a cache we cannot write only costs a re-embed next time
        log.warning("could not write the policy embedding cache: %s", e)
    return vectors


def _resolve(use_embeddings: bool | None) -> bool:
    if use_embeddings is None:
        use_embeddings = available()
        if not use_embeddings:
            warn_no_key("policy search")
    return use_embeddings


def _search_many(
    queries: list[str], k: int, client, use_embeddings: bool | None
) -> tuple[list[list[PolicyClause]], Usage]:
    """Top k clauses for each query; all queries are embedded in one request."""
    clauses = load_policy()
    usage = Usage()
    scores = [_minmax(_bm25_scores(q, clauses)) for q in queries]
    if _resolve(use_embeddings):
        clause_vecs = _clause_vectors(clauses, client, usage)
        query_vecs = None
        if clause_vecs is not None:
            query_vecs, u = embed(queries, client=client)
            usage.add(u)
        if query_vecs is not None:
            for i, qv in enumerate(query_vecs):
                cos = _minmax([_cosine(qv, cv) for cv in clause_vecs])
                scores[i] = [(b + c) / 2 for b, c in zip(scores[i], cos, strict=True)]
        else:
            log.warning("policy search: embeddings unavailable, using BM25 only")
    ranked = []
    for s in scores:
        order = sorted(range(len(clauses)), key=lambda j: (-s[j], j))  # ties: policy order
        ranked.append([clauses[j] for j in order[:k]])
    return ranked, usage


def search_policy(
    query: str, k: int = K, *, client=None, use_embeddings: bool | None = None
) -> tuple[list[PolicyClause], Usage]:
    """Top k clauses for query. use_embeddings=None means: hybrid when a key is available."""
    ranked, usage = _search_many([query], k, client, use_embeddings)
    return ranked[0], usage


def _trace_in(inputs: dict) -> dict:
    state = inputs.get("state")
    return {
        "case_id": getattr(state, "case_id", None),
        "queries": len(CRITERION_QUERIES),
        "use_embeddings": inputs.get("use_embeddings"),
    }


def _trace_out(out) -> dict:
    """In the retriever format LangSmith shows as documents. Policy text is public (the
    fixed CRHP-RAD-014 clauses), never case data."""
    clauses, usage = out
    return {
        "documents": [
            {
                "type": "Document",
                "page_content": c.text,
                "metadata": {"clause_id": c.clause_id, "criterion": c.criterion.value},
            }
            for c in clauses
        ],
        "embed_tokens": usage.total,
    }


@traceable(
    name="policy.clauses_for_case",
    run_type="retriever",
    process_inputs=_trace_in,
    process_outputs=_trace_out,
)
def clauses_for_case(
    state: CaseState, *, client=None, use_embeddings: bool | None = None
) -> tuple[list[PolicyClause], Usage]:
    """Union of the top clauses for the seven criterion queries, in clause-ID (policy) order.

    The queries are the fixed CRITERION_QUERIES (every case is checked against C1-C7), so
    no case text leaves the machine here; `state` is kept for case-specific queries later.
    """
    ranked, usage = _search_many(list(CRITERION_QUERIES.values()), K, client, use_embeddings)
    found = {c.clause_id for top in ranked for c in top}
    return [c for c in load_policy() if c.clause_id in found], usage


def policy_recall_by_criterion(
    use_embeddings: bool, client=None
) -> tuple[dict[CriterionId, float], Usage]:
    """Per criterion query: the share of that criterion's clauses found in the query's top 3;
    the denominator is capped at min(3, number of relevant clauses)."""
    queries = list(CRITERION_QUERIES.items())
    ranked, usage = _search_many([q for _, q in queries], 3, client, use_embeddings)
    clauses = load_policy()
    recalls = {}
    for (cid, _), top in zip(queries, ranked, strict=True):
        relevant = {c.clause_id for c in clauses if c.criterion is cid}
        hits = len(relevant & {c.clause_id for c in top})
        recalls[cid] = hits / min(3, len(relevant))
    return recalls, usage


def policy_recall_at_3(use_embeddings: bool, client=None) -> float:
    """Mean of policy_recall_by_criterion over the seven criterion queries."""
    recalls, _ = policy_recall_by_criterion(use_embeddings, client)
    return sum(recalls.values()) / len(recalls)
