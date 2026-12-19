from datetime import date

from conftest import AS_OF, CASE_001

from priorauth.rules.engine import assess, npi_is_valid
from priorauth.schemas import CriterionId as C
from priorauth.schemas import CriterionStatus as S
from priorauth.schemas import DocumentType, GoldCase, Route

THERAPY = "therapy_record.pdf"


def run(case, as_of=AS_OF):
    r = assess(case.facts, case.documents, as_of)
    return r, {c.criterion: c.status for c in r.criteria}


def test_case_001_matches_gold(case):
    gold = GoldCase.model_validate_json((CASE_001 / "gold.json").read_text("utf-8"))
    r, s = run(case, gold.as_of)
    assert s == gold.criteria
    assert r.route is gold.route
    assert r.missing_documents == []


def test_every_result_cites_existing_clauses(case):
    from priorauth.policy.loader import clause_ids

    r, _ = run(case)
    for c in r.criteria:
        assert c.policy_clauses and set(c.policy_clauses) <= clause_ids(), c


def test_missing_therapy_record_requests_documents(case):
    r, s = run(case.drop_doc(DocumentType.THERAPY_RECORD))
    assert s[C.C4] is S.UNKNOWN
    assert s[C.C7] is S.NOT_MET
    assert [m.doc_type for m in r.missing_documents] == [DocumentType.THERAPY_RECORD]
    assert r.route is Route.REQUEST_DOCUMENTS


def test_cauda_equina_waives_therapy_and_is_expedited(case):
    case.drop_doc(DocumentType.THERAPY_RECORD).set("red_flags", ["cauda_equina"])
    r, s = run(case)
    assert s[C.C5] is S.MET
    assert s[C.C4] is S.EXCEPTION_APPLIES
    assert s[C.C7] is S.MET  # therapy records not required under C5
    assert r.route is Route.EXPEDITED


def test_malignancy_red_flag_is_not_expedited(case):
    r, s = run(case.set("red_flags", ["malignancy"]))
    assert s[C.C4] is S.EXCEPTION_APPLIES
    assert r.route is Route.STANDARD


def test_recent_mri_is_not_eligible(case):
    r, s = run(case.set("prior_lumbar_mri_date", "2026-06-01"))
    assert s[C.C6] is S.NOT_MET
    assert r.route is Route.NOT_ELIGIBLE


def test_recent_mri_with_planned_surgery_needs_prior_report(case):
    r, s = run(case.set("prior_lumbar_mri_date", "2026-06-01").set("surgery_planned", True))
    assert s[C.C6] is S.MET
    assert s[C.C7] is S.NOT_MET
    assert [m.doc_type for m in r.missing_documents] == [DocumentType.PRIOR_IMAGING_REPORT]
    assert r.route is Route.REQUEST_DOCUMENTS


def test_too_little_therapy_is_not_eligible(case):
    r, s = run(case.set("therapy_end_date", "2026-10-10"))
    assert s[C.C4] is S.NOT_MET
    assert r.route is Route.NOT_ELIGIBLE


def test_too_little_therapy_without_a_clinical_note_requests_documents(case):
    # No readable note: a red flag (C5) could still waive therapy, so short therapy alone
    # must not close the case as not eligible. Fail safe: ask for the note.
    case.drop_doc(DocumentType.CLINICAL_NOTE).set("therapy_end_date", "2026-10-10")
    r, s = run(case)
    assert s[C.C5] is S.UNKNOWN
    assert s[C.C4] is S.NOT_MET
    assert r.route is Route.REQUEST_DOCUMENTS


def test_conflicting_therapy_dates_use_therapy_record(case):
    # The note says therapy started a month later; the therapy record wins (C4.4).
    case.set("therapy_start_date", "2026-10-15", only_file="clinical_note.docx")
    r, s = run(case)
    c4 = next(c for c in r.criteria if c.criterion is C.C4)
    assert s[C.C4] is S.MET
    assert "C4.4" in c4.policy_clauses
    assert c4.conflicts and "therapy_start_date" in c4.conflicts[0]


def test_conflicting_dates_can_change_the_outcome(case):
    # If the therapy record itself shows a short course, the longer note dates don't help.
    case.set("therapy_start_date", "2026-10-15", only_file=THERAPY)
    _, s = run(case)
    assert s[C.C4] is S.NOT_MET


def test_old_order_fails_c2(case):
    r, s = run(case, as_of=date(2027, 1, 10))
    assert s[C.C2] is S.NOT_MET
    assert r.route is Route.REQUEST_DOCUMENTS


def test_invalid_npi_fails_c2(case):
    _, s = run(case.set("ordering_provider_npi", "1634829076"))
    assert s[C.C2] is S.NOT_MET


def test_nonspecific_diagnosis_fails_c3_unless_red_flag(case):
    case.set("icd10_codes", ["M54.50"])
    _, s = run(case)
    assert s[C.C3] is S.NOT_MET
    _, s = run(case.set("red_flags", ["fracture"]))
    assert s[C.C3] is S.MET


def test_member_id_mismatch_fails_c1(case):
    _, s = run(case.set("member_id", "CRH000000000", only_file="insurance_card.png"))
    assert s[C.C1] is S.NOT_MET


def test_service_after_coverage_ends_fails_c1(case):
    _, s = run(case.set("planned_service_date", "2027-01-05"))
    assert s[C.C1] is S.NOT_MET


def test_npi_check_digit():
    assert npi_is_valid("1234567893")  # CMS published example
    assert npi_is_valid("1634829075")
    assert not npi_is_valid("1234567890")
    assert not npi_is_valid("12345")
    assert not npi_is_valid(None)


def test_oracle_applies_note_overrides(tmp_path):
    from test_render import render_variant

    from priorauth.intake.oracle import oracle_intake

    case_dir, _ = render_variant(
        tmp_path, details={"note_overrides": {"therapy_end_date": "2026-11-20"}}
    )
    documents, facts = oracle_intake(case_dir / "documents")
    ends = {f.source.file: f.value for f in facts if f.name == "therapy_end_date"}
    assert ends["clinical_note.docx"] == "2026-11-20"
    assert ends["therapy_record.pdf"] == "2026-11-07"
    c4 = next(c for c in assess(facts, documents, AS_OF).criteria if c.criterion == "C4")
    assert c4.conflicts
