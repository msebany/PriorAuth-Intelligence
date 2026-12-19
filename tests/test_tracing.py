"""priorauth.tracing: graph runs are traced with the case state masked.

A whole run (to the approval gate, then the reviewer's decision) goes through the real
service path with a masking client whose network calls are replaced by a recorder, so the
check is on what would be sent. Offline: nothing leaves the process.
"""

import json

import pytest

pytest.importorskip("langgraph")
pytest.importorskip("langsmith")

from conftest import AS_OF, CASE_001

from priorauth import tracing
from priorauth.agents.graph import build_graph
from priorauth.intake.oracle import oracle_intake
from priorauth.schemas import (
    ApprovalDecision,
    CaseDocument,
    DocumentType,
    Fact,
    ReviewerMessage,
    SourceRef,
)
from priorauth.service import runs

DOC_TEXT = "Patient reports low back pain radiating to the left leg since March."
NOTE = "Checked the PT dates against the referral."


def _intake_with_text(case_dir: str):
    """oracle_intake, with document text (the oracle leaves it empty)."""
    docs, facts = oracle_intake(case_dir)
    return [d.model_copy(update={"text": DOC_TEXT}) for d in docs], facts


def _recording_client():
    client = tracing.make_masking_client(
        api_key="test", api_url="http://127.0.0.1:9", auto_batch_tracing=False
    )
    client.sent = []
    client._create_run = lambda run, **kw: client.sent.append(run)
    client._update_run = lambda run, **kw: client.sent.append(run)
    return client


@pytest.fixture
def traced_run(tmp_path, monkeypatch):
    """A whole case run traced with a recording masking client: (sent runs, final state)."""
    from langsmith import tracing_context

    # Any client other than the recorder (a fallback default tracer) can reach nothing.
    monkeypatch.setenv("LANGSMITH_ENDPOINT", "http://127.0.0.1:9")
    monkeypatch.setenv("LANGSMITH_API_KEY", "test")
    rec = _recording_client()
    monkeypatch.setattr(tracing, "masking_client", lambda: rec)
    graph = build_graph(intake_fn=_intake_with_text, output_dir=tmp_path, use_gemini=False)
    with tracing_context(enabled=True):
        config, _ = runs.prepare(graph, CASE_001, AS_OF)
        state = runs.resume(graph, config, ApprovalDecision.APPROVED, "Dana Reviewer", NOTE)
    assert len(rec.sent) > 20  # the graph runs went through the masking client
    return rec.sent, state


def test_graph_runs_send_no_case_text(traced_run):
    sent, state = traced_run
    blob = json.dumps(sent, default=str)
    quote = next(f.source.quote for f in state.facts if f.source.quote)
    member_id = next(f.value for f in state.facts if f.name == "member_id")
    secrets = {
        "document text": DOC_TEXT,
        "fact value": str(member_id),
        "quote": quote,
        "letter": state.packet.letter_text[40:100],
        "claim": state.packet.claims[0].text,
        "rationale": state.readiness.criteria[0].rationale,
        "reviewer": "Dana Reviewer",
        "note": NOTE,
    }
    leaked = [name for name, text in secrets.items() if text in blob]
    assert leaked == []


def test_graph_runs_keep_the_structure(traced_run):
    sent, state = traced_run
    names = {r.get("name") for r in sent}
    assert {"prepare_case", "review_decision", "intake_documents", "await_approval"} <= names
    blob = json.dumps(sent, default=str)
    # statuses, routes, steps, file names and clause ids stay readable
    assert state.readiness.criteria[0].status.value in blob
    assert state.packet.route.value in blob
    assert "assess_readiness" in blob
    assert state.documents[0].file in blob
    assert "member_id" in blob  # the fact's name, not its value
    assert f"[{len(DOC_TEXT)} characters hidden]" in blob
    # the approval gate's interrupt keeps only its type
    (gate,) = [r for r in sent if r.get("name") == "await_approval" and r.get("error")]
    assert gate["error"].startswith("GraphInterrupt [")


def test_mask_rules():
    doc = CaseDocument(
        file="referral.pdf", doc_type=DocumentType.REFERRAL_ORDER, text="secret text"
    )
    fact = Fact(
        name="member_id", value="1970-01-02", source=SourceRef(file="a.pdf", line=3, quote="q")
    )
    msg = ReviewerMessage(role="coordinator", content="the answer", citations=["a.pdf:3"])
    masked = tracing.mask({"documents": [doc], "facts": [fact], "chat": [msg], "n": 3})
    assert masked["documents"][0]["file"] == "referral.pdf"
    assert masked["documents"][0]["doc_type"] is DocumentType.REFERRAL_ORDER
    assert masked["documents"][0]["text"] == "[11 characters hidden]"
    assert masked["facts"][0] == {
        "name": "member_id",
        "value": "[10 characters hidden]",
        "source": {"file": "a.pdf", "page": None, "line": 3, "quote": "[1 characters hidden]"},
        "confidence": None,
    }
    assert masked["chat"][0]["content"] == "[10 characters hidden]"
    assert masked["chat"][0]["citations"] == ["a.pdf:3"]
    assert masked["n"] == 3
    # plain dicts (Gemini runs, already masked by gemini.py) pass through
    gemini_out = {"content": '{"x": 3}', "role": "assistant"}
    assert tracing.mask(gemini_out) == gemini_out


def test_mask_error_keeps_only_the_type():
    assert tracing.mask_error("ValueError('dob 1970-01-02')\nTraceback ...").startswith(
        "ValueError ["
    )
    assert "1970" not in tracing.mask_error("ValueError: dob 1970-01-02")
    assert tracing.mask_error(None) is None


def test_no_tracer_while_tracing_is_off():
    assert "callbacks" not in runs.thread_config("case_001")  # conftest: tracing off


# --- Root run config, trace links, feedback ------------------------------------------


def test_run_config_names_the_root_run_with_ids_and_settings_only():
    from uuid import uuid4

    run_id = uuid4()
    config = tracing.run_config("case_001", run_id=run_id, tags=["cli"])
    assert config["run_name"] == "prepare_case"
    assert config["run_id"] == run_id
    meta = config["metadata"]
    assert set(meta) == {"case_id", "env", "model", "app_version"}
    assert meta["case_id"] == "case_001"
    assert meta["model"] and meta["app_version"]
    assert config["tags"] == [meta["env"], "cli"]
    assert "callbacks" not in config  # conftest: tracing off


def test_thread_config_adds_the_thread_to_run_config():
    config = runs.thread_config("case_001")
    assert config["configurable"] == {"thread_id": "case_001"}
    assert config["run_name"] == runs.RUN_NAME == "prepare_case"
    assert config["metadata"]["case_id"] == "case_001"
    assert "run_id" not in config


class _Project:
    id = "11111111-2222-3333-4444-555555555555"
    url = "https://smith.example/o/tenant/projects/p/11111111-2222-3333-4444-555555555555"


def test_trace_url_and_feedback_do_nothing_while_tracing_is_off(monkeypatch):
    def boom(*a, **kw):
        raise AssertionError("no LangSmith call while tracing is off")

    monkeypatch.setattr(tracing, "_project", boom)
    monkeypatch.setattr(tracing, "masking_client", boom)
    assert tracing.trace_url("run-1") is None
    assert tracing.send_feedback("run-1", "reviewer_decision", 1) is False


def test_trace_url_is_the_projects_url_plus_the_run(monkeypatch):
    from langsmith import tracing_context

    monkeypatch.setattr(tracing, "_project", lambda name: _Project())
    with tracing_context(enabled=True):
        url = tracing.trace_url("abc")
    assert url == f"{_Project.url}/r/abc?poll=true"


def test_send_feedback_gives_the_project_id_as_session_id(monkeypatch):
    from langsmith import tracing_context

    sent = []

    class Client:
        def create_feedback(self, **kw):
            sent.append(kw)

    monkeypatch.setattr(tracing, "masking_client", lambda: Client())
    monkeypatch.setattr(tracing, "_project", lambda name: _Project())
    with tracing_context(enabled=True):
        ok = tracing.send_feedback("run-1", "reviewer_decision", 1, "looks right")
    assert ok is True
    assert sent == [
        {
            "run_id": "run-1",
            "trace_id": "run-1",
            "key": "reviewer_decision",
            "score": 1,
            "comment": "looks right",
            "session_id": _Project.id,
        }
    ]


def test_trace_url_and_feedback_never_raise(monkeypatch):
    from langsmith import tracing_context

    def down(name):
        raise ConnectionError("LangSmith is down")

    monkeypatch.setattr(tracing, "_project", down)
    monkeypatch.setattr(tracing, "masking_client", lambda: object())  # never a real client
    with tracing_context(enabled=True):
        assert tracing.trace_url("abc") is None
        assert tracing.send_feedback("abc", "reviewer_decision", 0) is False


def test_flush_traces_without_a_client_is_a_no_op():
    tracing.flush_traces()


# --- Our own @traceable runs inside a node: named, nested, and without case text ----------

STEP_RUNS = {
    "intake.run",
    "intake.read_document",
    "intake.classify_page",
    "intake.extract_rules",
    "policy.clauses_for_case",
    "rules.assess",
    "risk.score",
    "packet.draft",
    "packet.qa_check",
}


def _secrets_of_case_001() -> dict[str, str]:
    """Text that must never reach a trace: a line of each document and some fact values."""
    from priorauth.intake.text import read_document

    secrets = {}
    for path in sorted((CASE_001 / "documents").iterdir()):
        lines = [ln.text for ln in read_document(path).lines if len(ln.text) > 25]
        if lines:
            secrets[f"line of {path.name}"] = lines[0]
    _, facts = oracle_intake(CASE_001 / "documents")
    for name in ("member_id", "member_name", "member_dob"):
        value = next((f.value for f in facts if f.name == name), None)
        if value:
            secrets[name] = str(value)
    return secrets


@pytest.fixture
def traced_real_intake(tmp_path, monkeypatch):
    """case_001 with the real (rules-only) intake, traced with a recording masking client."""
    from functools import partial

    pytest.importorskip("pdfplumber")
    pytest.importorskip("sklearn")
    from langsmith import tracing_context

    from priorauth.intake.tool import intake_documents

    monkeypatch.setenv("LANGSMITH_ENDPOINT", "http://127.0.0.1:9")
    monkeypatch.setenv("LANGSMITH_API_KEY", "test")
    rec = _recording_client()
    monkeypatch.setattr(tracing, "masking_client", lambda: rec)
    graph = build_graph(
        intake_fn=partial(intake_documents, use_llm=False), output_dir=tmp_path, use_gemini=False
    )
    with tracing_context(enabled=True):
        runs.prepare(graph, CASE_001, AS_OF)
    return rec.sent


def _by_name(sent: list[dict]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for r in sent:
        out.setdefault(r.get("name"), []).append(r)
    return out


def test_step_runs_are_in_the_case_trace(traced_real_intake):
    sent = traced_real_intake
    by_name = _by_name(sent)
    assert set(by_name) >= STEP_RUNS, STEP_RUNS - set(by_name)
    (root,) = {r["trace_id"] for r in by_name["prepare_case"]}
    assert {r["trace_id"] for r in sent} == {root}  # one trace, nothing orphaned
    assert len(by_name["intake.read_document"]) // 2 == 4  # create + update per document


def test_step_runs_send_no_case_text(traced_real_intake):
    blob = json.dumps(traced_real_intake, default=str)
    secrets = _secrets_of_case_001()
    assert len(secrets) >= 5, secrets.keys()  # documents' lines and fact values to look for
    leaked = [name for name, text in secrets.items() if text in blob]
    assert leaked == []


def test_step_runs_keep_ids_and_statuses(traced_real_intake):
    by_name = _by_name(traced_real_intake)
    outputs = {
        name: next(r["outputs"] for r in runs_ if r.get("outputs"))
        for name, runs_ in by_name.items()
        if name in STEP_RUNS
    }
    assert set(outputs["rules.assess"]["criteria"]) == {f"C{i}" for i in range(1, 8)}
    assert outputs["intake.classify_page"]["doc_type"]
    assert "member_id" in outputs["intake.run"]["names"]  # the fact's name, not its value
    assert outputs["policy.clauses_for_case"]["documents"][0]["metadata"]["clause_id"]
    meta = next(r for r in by_name["rules.assess"] if r.get("extra"))["extra"]["metadata"]
    assert meta["policy"] == "CRHP-RAD-014"


def test_gap_fill_run_holds_the_gemini_call_without_document_text(monkeypatch):
    from fakes import FakeGemini
    from langchain_core.runnables import RunnableLambda
    from langchain_core.tracers import LangChainTracer
    from langsmith import tracing_context

    from priorauth.intake.llm import fill_gaps
    from priorauth.intake.text import read_document

    doc = read_document(CASE_001 / "documents" / "clinical_note.docx")
    rec = _recording_client()
    with tracing_context(enabled=True):
        tracer = LangChainTracer(client=rec)
        RunnableLambda(
            lambda _: fill_gaps(doc, DocumentType.CLINICAL_NOTE, [], client=FakeGemini())
        ).invoke(None, config={"callbacks": [tracer]})

    by_name = _by_name(rec.sent)
    (gap,) = {r["id"] for r in by_name["intake.gemini_gap_fill"]}
    parents = {r.get("parent_run_id") for r in by_name["gemini.generate_content"]} - {None}
    assert parents == {gap}  # the Gemini call nests under the gap-fill run
    blob = json.dumps(rec.sent, default=str)
    assert not [ln.text for ln in doc.lines if len(ln.text) > 25 and ln.text in blob]


def test_ocr_run_never_holds_the_image(monkeypatch):
    from langchain_core.runnables import RunnableLambda
    from langchain_core.tracers import LangChainTracer
    from langsmith import tracing_context
    from PIL import Image

    from priorauth.intake import text

    monkeypatch.setattr(text, "_configure", lambda: False)  # no Tesseract call needed
    rec = _recording_client()
    with tracing_context(enabled=True):
        tracer = LangChainTracer(client=rec)
        RunnableLambda(lambda _: text.ocr_image(Image.new("RGB", (40, 20)))).invoke(
            None, config={"callbacks": [tracer]}
        )
    (run,) = [r for r in rec.sent if r.get("name") == "intake.ocr_page" and r.get("inputs")]
    assert run["inputs"] == {"size": [40, 20]}  # sent as JSON


# --- pytest sends nothing (conftest) ------------------------------------------------------


def test_a_stale_legacy_tracing_variable_cannot_switch_tracing_on(monkeypatch):
    from langsmith.utils import get_env_var, tracing_is_enabled

    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "true")
    monkeypatch.setenv("LANGCHAIN_TRACING", "true")
    get_env_var.cache_clear()
    assert tracing_is_enabled() is False
    assert tracing.tracing_on() is False


def test_traced_functions_send_nothing_under_pytest(monkeypatch, tmp_path):
    """Every way a langsmith Client sends runs is replaced by a recorder: a decorated
    function and a whole graph run must not reach any of them."""
    from langsmith import Client

    sent = []
    for method in ("create_run", "_create_run", "batch_ingest_runs", "multipart_ingest"):
        monkeypatch.setattr(Client, method, lambda *a, _m=method, **kw: sent.append(_m))

    from priorauth.rules.engine import assess

    documents, facts = oracle_intake(CASE_001 / "documents")
    assess(facts, documents, AS_OF)
    graph = build_graph(intake_fn=oracle_intake, output_dir=tmp_path, use_gemini=False)
    runs.prepare(graph, CASE_001, AS_OF)
    tracing.flush_traces()
    assert sent == []
