"""Deterministic rules for CRHP-RAD-014 criteria C1-C7.

Input: the facts the intake tool extracted, the list of documents and the date the
request is prepared. Output: a Readiness with one CriterionResult per criterion, the
missing documents and the route. No LLM is involved, so the same input always gives
the same answer, and every result cites the clauses and the fact sources it used.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from priorauth.schemas import (
    CPT_LUMBAR_MRI,
    EXPEDITED_RED_FLAGS,
    POLICY_ID,
    CaseDocument,
    CriterionId,
    CriterionResult,
    CriterionStatus,
    DocumentType,
    Fact,
    MissingDocument,
    Readiness,
    RedFlag,
    Route,
    SourceRef,
)
from priorauth.tracing import facts_summary, traceable

QUALIFYING_ICD10 = frozenset(
    {"M54.16", "M54.17", "M51.16", "M51.17", "M48.061", "M48.062", "M43.16"}
)
COVERED_PLAN_TYPES = frozenset({"commercial", "medicare_advantage"})
MIN_CONSERVATIVE_DAYS = 42  # C4.1: six weeks
CONSERVATIVE_WINDOW = timedelta(days=183)  # C4.1: within 6 months before the order
ORDER_MAX_AGE_DAYS = 30  # C2.4
NOTE_MAX_GAP_DAYS = 30  # C3.3
PRIOR_MRI_WINDOW_DAYS = 365  # C6.1

M, NM, UNK = CriterionStatus.MET, CriterionStatus.NOT_MET, CriterionStatus.UNKNOWN


def npi_is_valid(npi: Any) -> bool:
    """10 digits with a valid Luhn check digit over the '80840' prefix (CMS NPI standard)."""
    s = str(npi or "")
    if len(s) != 10 or not s.isdigit():
        return False
    total = 0
    for i, ch in enumerate(reversed("80840" + s[:9])):
        d = int(ch)
        if i % 2 == 0:
            d = d * 2 - 9 if d * 2 > 9 else d * 2
        total += d
    return (10 - total % 10) % 10 == int(s[9])


def _date(v: Any) -> date | None:
    if v is None or v == "":
        return None
    return v if isinstance(v, date) else date.fromisoformat(str(v))


class _View:
    """Convenient read access to facts and documents."""

    def __init__(self, facts: list[Fact], documents: list[CaseDocument]):
        self.facts = facts
        self.types = {d.file: d.doc_type for d in documents}

    def has_doc(self, *types: DocumentType) -> bool:
        return any(t in types for t in self.types.values())

    def all(self, name: str) -> list[Fact]:
        return [f for f in self.facts if f.name == name]

    def get(self, name: str, prefer: DocumentType | None = None) -> Fact | None:
        found = self.all(name)
        if prefer is not None:
            found.sort(key=lambda f: self.types.get(f.source.file) != prefer)
        return found[0] if found else None

    def value(self, name: str, prefer: DocumentType | None = None) -> Any:
        f = self.get(name, prefer)
        return None if f is None else f.value

    def refs(self, *names: str) -> list[SourceRef]:
        return [f.source for n in names for f in self.all(n)]


def _result(
    cid: CriterionId,
    status: CriterionStatus,
    why: str,
    clauses: list[str],
    evidence: list[SourceRef] | None = None,
    conflicts: list[str] | None = None,
) -> CriterionResult:
    return CriterionResult(
        criterion=cid,
        status=status,
        rationale=why,
        policy_clauses=clauses,
        evidence=evidence or [],
        conflicts=conflicts or [],
    )


# ---------------------------------------------------------------------------
# One function per criterion
# ---------------------------------------------------------------------------


def _name_tokens(value: Any) -> frozenset[str]:
    """A name's words, case and punctuation ignored: "DANA M. Whitfield" -> {dana, m, whitfield}."""
    return frozenset("".join(c if c.isalnum() else " " for c in str(value).casefold()).split())


def _same_name(a: Any, b: Any) -> bool:
    """Same person's name: equal words, or one name's words all in the other's (a middle
    initial, or a surname lost to OCR, is not a conflict)."""
    ta, tb = _name_tokens(a), _name_tokens(b)
    return bool(ta and tb) and (ta <= tb or tb <= ta)


def _same_date(a: Any, b: Any) -> bool:
    """Same date; values that are not ISO dates are compared as text."""
    try:
        return _date(a) == _date(b)
    except ValueError:
        return str(a).strip() == str(b).strip()


def _identity_conflicts(v: _View) -> tuple[list[str], bool]:
    """Disagreements in member_name / member_dob between documents of the case, for the
    reviewer (status and route are not changed). Second value: the referral order is one of
    the disagreeing documents, so the conflict also concerns the order (C2)."""
    same = {"member_name": _same_name, "member_dob": _same_date}
    conflicts: list[str] = []
    involves_order = False
    for name, equal in same.items():
        facts = [f for f in v.all(name) if f.value not in (None, "")]
        odd = {
            f.source.file
            for f in facts
            for g in facts
            if f.source.file != g.source.file and not equal(f.value, g.value)
        }
        if not odd:
            continue
        seen = sorted({(f.source.file, str(f.value)) for f in facts if f.source.file in odd})
        listed = ", ".join(f"'{val}' ({file})" for file, val in seen)
        conflicts.append(
            f"{name} differs across documents: {listed}; confirm the patient's identity (C1.2)."
        )
        involves_order |= any(v.types.get(file) is DocumentType.REFERRAL_ORDER for file, _ in seen)
    return conflicts, involves_order


def _c1(v: _View, as_of: date) -> CriterionResult:
    ev = v.refs("member_id", "plan_type", "coverage_start", "coverage_end")
    start, end = _date(v.value("coverage_start")), _date(v.value("coverage_end"))
    if start is None:
        return _result(
            CriterionId.C1,
            UNK,
            "No coverage dates found; insurance card or eligibility record needed.",
            ["C1.1", "C7.1"],
            ev,
        )
    ids = {str(f.value) for f in v.all("member_id")}
    if len(ids) > 1:
        return _result(
            CriterionId.C1,
            NM,
            f"Member IDs disagree across documents: {sorted(ids)}.",
            ["C1.2"],
            ev,
        )
    plan_type = v.value("plan_type")
    if plan_type is not None and plan_type not in COVERED_PLAN_TYPES:
        return _result(
            CriterionId.C1,
            NM,
            f"Plan type '{plan_type}' does not cover advanced imaging.",
            ["C1.3"],
            ev,
        )
    service = _date(v.value("planned_service_date")) or as_of
    if start <= service and (end is None or service <= end):
        return _result(
            CriterionId.C1,
            M,
            f"Coverage is active on the service date {service}.",
            ["C1.1", "C1.2"],
            ev,
        )
    return _result(
        CriterionId.C1,
        NM,
        f"Coverage ({start} to {end}) is not active on the service date {service}.",
        ["C1.1"],
        ev,
    )


def _c2(v: _View, as_of: date) -> CriterionResult:
    ev = v.refs(
        "cpt_code",
        "ordering_provider_name",
        "ordering_provider_npi",
        "icd10_codes",
        "order_signed",
        "order_date",
    )
    if not v.has_doc(DocumentType.REFERRAL_ORDER):
        return _result(CriterionId.C2, UNK, "No order or referral found.", ["C2.1", "C7.1"], ev)
    problems: list[tuple[str, str]] = []
    if str(v.value("cpt_code")) != CPT_LUMBAR_MRI:
        problems.append(("C2.1", f"procedure is not CPT {CPT_LUMBAR_MRI}"))
    if not v.value("ordering_provider_name"):
        problems.append(("C2.2", "ordering provider name missing"))
    if not npi_is_valid(v.value("ordering_provider_npi")):
        problems.append(("C2.2", "NPI missing or invalid"))
    if not v.value("icd10_codes"):
        problems.append(("C2.3", "no ICD-10-CM diagnosis code"))
    order_date = _date(v.value("order_date"))
    if v.value("order_signed") is not True:
        problems.append(("C2.4", "order is not signed"))
    if order_date is None:
        problems.append(("C2.4", "order is not dated"))
    elif not 0 <= (as_of - order_date).days <= ORDER_MAX_AGE_DAYS:
        age = f"order dated {order_date} is not within {ORDER_MAX_AGE_DAYS} days before {as_of}"
        problems.append(("C2.4", age))
    if problems:
        return _result(
            CriterionId.C2,
            NM,
            "Order incomplete: " + "; ".join(p for _, p in problems) + ".",
            sorted({c for c, _ in problems}),
            ev,
        )
    return _result(
        CriterionId.C2,
        M,
        "Order names CPT 72148, a provider with a valid NPI, a "
        "diagnosis, and is signed and dated within 30 days.",
        ["C2.1", "C2.2", "C2.3", "C2.4"],
        ev,
    )


def _c3(v: _View, c5: CriterionResult) -> CriterionResult:
    ev = v.refs("icd10_codes", "clinical_note_date")
    codes = list(v.value("icd10_codes") or [])
    if not codes:
        return _result(CriterionId.C3, UNK, "No diagnosis code found.", ["C3.1"], ev)
    qualifying = [c for c in codes if c in QUALIFYING_ICD10]
    if not qualifying:
        if c5.status is M:
            return _result(
                CriterionId.C3,
                M,
                f"Codes {codes} are non-specific, but the C5 red-flag exception applies.",
                ["C3.2", "C5.1"],
                ev + c5.evidence,
            )
        return _result(
            CriterionId.C3, NM, f"No qualifying diagnosis among {codes}.", ["C3.1", "C3.2"], ev
        )
    note_date, order_date = _date(v.value("clinical_note_date")), _date(v.value("order_date"))
    if note_date is None or order_date is None:
        return _result(
            CriterionId.C3,
            UNK,
            f"{qualifying} qualifies, but no dated clinical note supports it.",
            ["C3.1", "C3.3"],
            ev,
        )
    if abs((order_date - note_date).days) > NOTE_MAX_GAP_DAYS:
        return _result(
            CriterionId.C3,
            UNK,
            f"Clinical note ({note_date}) is more than "
            f"{NOTE_MAX_GAP_DAYS} days from the order ({order_date}); a recent note "
            "is needed.",
            ["C3.3"],
            ev,
        )
    return _result(
        CriterionId.C3,
        M,
        f"Qualifying diagnosis {', '.join(qualifying)}, supported "
        f"by the clinical note of {note_date}.",
        ["C3.1", "C3.3"],
        ev,
    )


def _c5(v: _View) -> CriterionResult:
    ev = v.refs("red_flags")
    if not v.has_doc(DocumentType.CLINICAL_NOTE):
        return _result(
            CriterionId.C5, UNK, "No clinical note to check for red flags.", ["C5.1"], ev
        )
    flags = [RedFlag(x) for x in (v.value("red_flags") or [])]
    if not flags:
        return _result(
            CriterionId.C5,
            CriterionStatus.NOT_APPLICABLE,
            "No red flags documented in the clinical note.",
            ["C5.1"],
            ev,
        )
    clauses = ["C5.1", "C5.2"] + (["C5.3"] if EXPEDITED_RED_FLAGS & set(flags) else [])
    return _result(
        CriterionId.C5, M, "Red flags documented: " + ", ".join(flags) + ".", clauses, ev
    )


def _c4(v: _View, c5: CriterionResult, as_of: date) -> CriterionResult:
    if c5.status is M:
        return _result(
            CriterionId.C4,
            CriterionStatus.EXCEPTION_APPLIES,
            "Conservative care is waived because the C5 red-flag exception applies.",
            ["C5.1"],
            c5.evidence,
        )
    ev = v.refs(
        "conservative_care_type", "therapy_start_date", "therapy_end_date", "symptoms_persist"
    )
    care = v.value("conservative_care_type")
    if care is None:
        return _result(
            CriterionId.C4, UNK, "No conservative care documented.", ["C4.1", "C4.2"], ev
        )
    if care == "physical_therapy" and not v.has_doc(DocumentType.THERAPY_RECORD):
        return _result(
            CriterionId.C4,
            UNK,
            "Physical therapy is mentioned, but therapy records are missing.",
            ["C4.3", "C7.2"],
            ev,
        )

    # C4.4: therapy records win over the clinical note when dates disagree.
    pt = DocumentType.THERAPY_RECORD
    start = _date(v.value("therapy_start_date", prefer=pt))
    end = _date(v.value("therapy_end_date", prefer=pt))
    conflicts = []
    for name in ("therapy_start_date", "therapy_end_date"):
        values = {str(f.value) for f in v.all(name)}
        if len(values) > 1:
            conflicts.append(
                f"{name} differs across documents {sorted(values)}; therapy "
                "record value used (C4.4)."
            )
    clauses = ["C4.1", "C4.2", "C4.3", "C4.5"] + (["C4.4"] if conflicts else [])
    if start is None or end is None:
        return _result(
            CriterionId.C4,
            UNK,
            "Therapy start or end date not documented.",
            ["C4.2"],
            ev,
            conflicts,
        )

    days = (end - start).days
    order_date = _date(v.value("order_date")) or as_of
    if days < MIN_CONSERVATIVE_DAYS:
        return _result(
            CriterionId.C4,
            NM,
            f"Conservative care lasted {days} days, less than {MIN_CONSERVATIVE_DAYS}.",
            clauses,
            ev,
            conflicts,
        )
    if start < order_date - CONSERVATIVE_WINDOW or end > order_date:
        return _result(
            CriterionId.C4,
            NM,
            f"Conservative care ({start} to {end}) is not within "
            f"the 6 months before the order ({order_date}).",
            clauses,
            ev,
            conflicts,
        )
    persist = v.value("symptoms_persist")
    if persist is None:
        return _result(
            CriterionId.C4,
            UNK,
            f"{days} days of care documented, but the note does "
            "not say whether symptoms persisted.",
            clauses,
            ev,
            conflicts,
        )
    if persist is not True:
        return _result(
            CriterionId.C4, NM, "Symptoms resolved with conservative care.", clauses, ev, conflicts
        )
    return _result(
        CriterionId.C4,
        M,
        f"{days} days of {care.replace('_', ' ')} ({start} to {end}) with persistent symptoms.",
        clauses,
        ev,
        conflicts,
    )


def _c6(v: _View, as_of: date) -> tuple[CriterionResult, bool]:
    """Returns the result and whether the C6.2 repeat-MRI exception was used."""
    ev = v.refs("prior_lumbar_mri_date", "new_neuro_findings", "surgery_planned")
    if not v.all("prior_lumbar_mri_date"):
        return _result(
            CriterionId.C6, UNK, "Clinical note does not state prior lumbar imaging.", ["C6.1"], ev
        ), False
    prior = _date(v.value("prior_lumbar_mri_date"))
    if prior is None:
        return _result(CriterionId.C6, M, "No prior lumbar MRI.", ["C6.1"], ev), False
    if (as_of - prior).days > PRIOR_MRI_WINDOW_DAYS:
        return _result(
            CriterionId.C6,
            M,
            f"Prior lumbar MRI ({prior}) is more than 12 months ago.",
            ["C6.1"],
            ev,
        ), False
    if v.value("new_neuro_findings") is True or v.value("surgery_planned") is True:
        return _result(
            CriterionId.C6,
            M,
            f"Prior MRI on {prior}, but new neurologic findings or planned surgery allow a repeat.",
            ["C6.1", "C6.2"],
            ev,
        ), True
    return _result(
        CriterionId.C6,
        NM,
        f"Lumbar MRI on {prior} is within 12 months and no repeat exception applies.",
        ["C6.1", "C6.2"],
        ev,
    ), False


def _c7(
    v: _View, needs_therapy: bool, needs_prior_report: bool
) -> tuple[CriterionResult, list[MissingDocument]]:
    required: list[tuple[tuple[DocumentType, ...], str, str]] = [
        ((DocumentType.REFERRAL_ORDER,), "Signed order or referral", "C7.1"),
        ((DocumentType.CLINICAL_NOTE,), "Clinical note within 30 days of the order", "C7.1"),
        (
            (DocumentType.INSURANCE_CARD, DocumentType.ELIGIBILITY_RECORD),
            "Insurance card or eligibility record",
            "C7.1",
        ),
    ]
    if needs_therapy:
        required.append(((DocumentType.THERAPY_RECORD,), "Therapy records", "C7.2"))
    if needs_prior_report:
        required.append(((DocumentType.PRIOR_IMAGING_REPORT,), "Prior MRI report", "C7.3"))
    missing = [
        MissingDocument(doc_type=types[0], reason=why, policy_clause=clause)
        for types, why, clause in required
        if not v.has_doc(*types)
    ]
    clauses = sorted({c for _, _, c in required})
    if missing:
        return _result(
            CriterionId.C7, NM, "Missing: " + "; ".join(m.reason for m in missing) + ".", clauses
        ), missing
    return _result(CriterionId.C7, M, "All required documents are present.", clauses), missing


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def _trace_in(inputs: dict) -> dict:
    return {
        **facts_summary(inputs.get("facts")),
        "documents": [d.file for d in inputs.get("documents") or []],
        "as_of": inputs.get("as_of"),
    }


def _trace_out(r: Readiness) -> dict:
    # Rationales quote fact values: statuses, route and counts only.
    return {
        "route": r.route.value,
        "criteria": {c.criterion.value: c.status.value for c in r.criteria},
        "missing_documents": len(r.missing_documents),
    }


@traceable(
    name="rules.assess",
    metadata={"policy": POLICY_ID},
    process_inputs=_trace_in,
    process_outputs=_trace_out,
)
def assess(facts: list[Fact], documents: list[CaseDocument], as_of: date) -> Readiness:
    v = _View(facts, documents)
    c5 = _c5(v)
    c4 = _c4(v, c5, as_of)
    c6, repeat_exception = _c6(v, as_of)
    needs_therapy = c5.status is not M and v.value("conservative_care_type") == "physical_therapy"
    c7, missing = _c7(v, needs_therapy, repeat_exception)
    c1, c2 = _c1(v, as_of), _c2(v, as_of)
    identity, involves_order = _identity_conflicts(v)
    if identity:
        c1 = c1.model_copy(update={"conflicts": [*c1.conflicts, *identity]})
        if involves_order:
            c2 = c2.model_copy(update={"conflicts": [*c2.conflicts, *identity]})
    criteria = [c1, c2, _c3(v, c5), c4, c5, c6, c7]
    return Readiness(criteria=criteria, missing_documents=missing, route=choose_route(criteria, v))


def choose_route(criteria: list[CriterionResult], v: _View) -> Route:
    """Map criterion results to a route, following the policy's outcome table."""
    s = {c.criterion: c.status for c in criteria}
    decisive = [CriterionId.C1, CriterionId.C3, CriterionId.C6]
    if s[CriterionId.C5] is not UNK:
        # A red flag (C5) waives conservative care, so C4 can only close the case once C5
        # is known; with no readable clinical note the route falls to request_documents.
        decisive.append(CriterionId.C4)
    if any(s[c] is NM for c in decisive):
        return Route.NOT_ELIGIBLE
    if UNK in s.values() or s[CriterionId.C2] is NM or s[CriterionId.C7] is NM:
        return Route.REQUEST_DOCUMENTS
    flags = {RedFlag(x) for x in (v.value("red_flags") or [])}
    if s[CriterionId.C5] is M and EXPEDITED_RED_FLAGS & flags:
        return Route.EXPEDITED
    return Route.STANDARD
