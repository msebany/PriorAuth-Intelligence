"""Request and response bodies of the HTTP API (the contract the frontend is generated from).

Bodies forbid unknown fields, so a typo in the frontend fails loudly with 422 instead of
being ignored.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from priorauth.accounts.passwords import MAX_LENGTH as PASSWORD_MAX_LENGTH
from priorauth.schemas import (
    Approval,
    CaseDocument,
    Fact,
    Packet,
    Readiness,
    ReviewerMessage,
    RunGuards,
)


class UploadedFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str = Field(max_length=2048, description="Vercel Blob URL from the client upload")
    name: str = Field(max_length=255, description="The file's original name (display only)")


class CreateCaseRequest(BaseModel):
    """Either files (1-10 uploads) or sample_case (e.g. "case_026"), not both."""

    model_config = ConfigDict(extra="forbid")

    files: list[UploadedFile] | None = None
    sample_case: str | None = Field(None, max_length=64)
    as_of: date | None = None

    @model_validator(mode="after")
    def _exactly_one_source(self) -> CreateCaseRequest:
        if (self.files is None) == (self.sample_case is None):
            raise ValueError("give either files or sample_case")
        return self


class CreateCaseResponse(BaseModel):
    case_id: str


class HealthChecks(BaseModel):
    database: bool
    tesseract: bool
    gemini_key: bool  # a key is configured; never the key itself


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"]
    version: str
    checks: HealthChecks


class CaseSummary(BaseModel):
    case_id: str
    status: str
    as_of: date | None
    route: str | None = Field(description="From the rules engine, once readiness is assessed.")
    risk: str | None = Field(description="Return-risk label: low | medium | high.")
    risk_score: float | None = Field(
        None, description="Return-risk probability (0-1), with the label."
    )
    member: str | None = Field(
        None, description="Member name masked on the server, e.g. 'J. D•••'; never the full name."
    )
    updated_at: datetime


class CaseList(BaseModel):
    items: list[CaseSummary]
    total: int
    page: int
    page_size: int


class CaseKpis(BaseModel):
    """The dashboard's cards, counted over every case."""

    awaiting_review: int = Field(description="Cases waiting at the approval gate.")
    missing_documents: int = Field(description="Cases routed to request documents.")
    high_risk: int = Field(description="Cases with a high return-risk label.")
    approved: int = Field(description="Cases with an approved, saved packet.")
    total: int


class DocumentInfo(BaseModel):
    """A stored document. Its text is never sent: fetch the file for the evidence viewer."""

    id: int
    name: str = Field(description="Server-side file name (what citations' SourceRef.file use).")
    original_name: str | None
    content_type: str | None
    size: int
    doc_type: str | None = None
    page_count: int | None = None
    is_scan: bool | None = None


class NumberedLine(BaseModel):
    number: int = Field(description="The line number citations use (SourceRef.line).")
    text: str = Field(description="Untrusted document text: show as plain text only.")
    ocr: bool = Field(description="Read by OCR: may hold recognition errors.")


class DocumentPage(BaseModel):
    """One page of a document as the numbered lines intake read (the evidence viewer)."""

    document_id: int
    name: str = Field(description="Server-side file name (SourceRef.file).")
    page: int | None = Field(description="The page (from 1); null for a DOCX, which has none.")
    page_count: int
    lines: list[NumberedLine]


class InjectionFlag(BaseModel):
    """A document line that reads like an instruction to an automated system. It was treated
    as data and ignored; the review screen shows it so the reviewer knows."""

    document_id: int
    name: str = Field(description="Server-side file name (SourceRef.file).")
    original_name: str | None
    page: int | None = Field(description="The page (from 1); null for a DOCX.")
    line: int = Field(description="The line number, as the evidence viewer numbers it.")
    excerpt: str = Field(description="Untrusted document text (at most 160 characters).")


class InjectionFlags(BaseModel):
    case_id: str
    checked: int = Field(description="Documents read.")
    unread: int = Field(description="Documents that could not be read, so were not checked.")
    flags: list[InjectionFlag]


class StepInfo(BaseModel):
    seq: int
    step: str
    at: datetime


class CaseDetail(BaseModel):
    case_id: str
    status: str
    as_of: date | None
    updated_at: datetime
    waiting_for_approval: bool
    current_step: str | None
    documents: list[DocumentInfo]
    steps: list[StepInfo]
    facts: list[Fact]
    readiness: Readiness | None
    packet: Packet | None
    approval: Approval
    reviewer_account_closed: bool = Field(
        False,
        description='The account of approval.reviewer was deleted: show "(account closed)".',
    )
    reviewer_chat: list[ReviewerMessage]
    guards: RunGuards | None
    errors: list[str]
    packet_saved: bool
    run_id: str | None
    trace_url: str | None


class RunStatusResponse(BaseModel):
    case_id: str
    status: str = Field(
        description="The case status: new, running, awaiting_approval, saved, rejected, "
        "changes_requested, finished or error."
    )
    run_status: Literal["not_started", "running", "awaiting_approval", "finished"]
    current_step: str | None
    steps: list[str]


class ApprovalRequest(BaseModel):
    """The decision only; the reviewer comes from the X-Reviewer header (the login)."""

    model_config = ConfigDict(extra="forbid")

    decision: Literal["approved", "rejected", "changes_requested"]
    note: str | None = Field(None, max_length=2000)


class FeedbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    score: Literal[0, 1] = Field(description="1 = thumbs up, 0 = thumbs down")
    comment: str | None = Field(None, max_length=2000)
    correction: str | None = Field(
        None, max_length=2000, description="What the output should have been (optional)"
    )


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=2000)


MetricStatus = Literal["met", "near", "not_met", "not_measured"]


class EvaluationMetric(BaseModel):
    """One proposal metric graded against its target (service/evaluation.py)."""

    key: str
    metric: str = Field(description="Display name, e.g. 'Key-field extraction'")
    target: str = Field(description="Target as text, e.g. '≥ 90%'")
    target_value: float
    value: float | None = Field(description="None when no report measures it yet")
    display: str = Field(description="Value as text, e.g. '95.2%' or '75 / 75'; '—' if none")
    status: MetricStatus
    note: str | None = None
    source: str | None = Field(None, description="Report and field, e.g. 'e2e_dev_rules'")


class ComparisonRow(BaseModel):
    """One intake metric for rules only vs rules + Gemini (fractions 0-1)."""

    key: str
    metric: str
    rules: float | None
    rules_gemini: float | None


class RouteMiss(BaseModel):
    """A dev case whose route differed from the reference (dataset folder name)."""

    case: str
    expected: str
    got: str


class EvaluationSummary(BaseModel):
    """Graded metrics for the Evaluation page, plus each report's summary block from
    reports/*.json (never per-case rows)."""

    reports: dict[str, dict[str, Any]]
    metrics: list[EvaluationMetric] = []
    comparison: list[ComparisonRow] = []
    route_misses: list[RouteMiss] = []
    langsmith_compare_url: str | None = None


class PacketResponse(BaseModel):
    case_id: str
    route: str
    packet: Packet
    readiness: Readiness
    saved_at: datetime


class AuditEvent(BaseModel):
    """One audit row (Reviewer Accounts Guide ch. 9). details holds only the small,
    allow-listed facts of its action (accounts/audit.DETAIL_KEYS)."""

    id: int
    at: datetime
    actor_id: str | None
    actor_username: str | None
    action: str
    target_type: Literal["user", "case", "system"] | None
    target_id: str | None
    target_label: str | None
    outcome: Literal["success", "failure", "denied"]
    ip: str | None
    user_agent: str | None
    details: dict[str, Any]


class AuditEventList(BaseModel):
    """One page of the audit log, newest first; total counts every matching row."""

    items: list[AuditEvent]
    total: int
    offset: int
    limit: int


# --- admin users (Reviewer Accounts Guide ch. 4) -------------------------------------------

Role = Literal["admin", "reviewer", "viewer"]
UserStatus = Literal["invited", "active", "disabled", "deleted"]
USERNAME_PATTERN = r"^[A-Za-z0-9._-]{1,64}$"
EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"  # shape only; the invite email proves it works


class AdminUser(BaseModel):
    """One account as an admin sees it. Never a password hash, a token or a token hash;
    failed sign-ins only as a count."""

    id: str
    username: str
    display_name: str
    email: str | None
    role: Role
    status: UserStatus
    created_at: datetime
    created_by: str | None
    last_login_at: datetime | None
    password_changed_at: datetime | None
    failed_attempts: int
    locked_until: datetime | None
    locked: bool = Field(description="Signed-in is refused until locked_until")
    invite_expires_at: datetime | None = Field(
        None, description="When the newest unused invite link stops working (invited only)"
    )
    deleted_at: datetime | None


class AdminUserList(BaseModel):
    """One page of users; total counts every matching user."""

    items: list[AdminUser]
    total: int
    offset: int
    limit: int


class AdminUserLink(BaseModel):
    """A user plus a one-time link: shown to the admin only in this response (copy link),
    and emailed when email_sent is true."""

    user: AdminUser
    invite_url: str | None = None
    reset_url: str | None = None
    email_sent: bool


class InviteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(pattern=USERNAME_PATTERN, description="Cannot be changed later")
    display_name: str = Field(min_length=1, max_length=100)
    email: str = Field(max_length=254, pattern=EMAIL_PATTERN)
    role: Role


class RoleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Role


class DeleteUserRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirm_username: str = Field(
        min_length=1, max_length=64, description="Must equal the user's username"
    )


# --- my account (Reviewer Accounts Guide ch. 10) -------------------------------------------

DisplayName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class Me(BaseModel):
    """The signed-in person's own account. Never a password hash or a token."""

    id: str
    username: str
    display_name: str
    email: str | None
    role: Role
    last_login_at: datetime | None = Field(description="When this person last signed in")
    last_login_ip: str | None = Field(description="From the audit log's last sign-in, if any")
    password_changed_at: datetime | None


class ProfileRequest(BaseModel):
    """Only the display name: username, role and email are an admin's to change (ch. 10)."""

    model_config = ConfigDict(extra="forbid")

    display_name: DisplayName


class PasswordChangeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_password: str = Field(min_length=1, max_length=4 * PASSWORD_MAX_LENGTH)
    # Room above PASSWORD_MAX_LENGTH so an over-long password gets weak_password/too_long,
    # not a validation error; the cap still keeps a 1 MB "password" from the hasher.
    new_password: str = Field(min_length=1, max_length=4 * PASSWORD_MAX_LENGTH)


class UserSession(BaseModel):
    """One of my signed-in sessions (ACC-19, guide ch. 10). Never the token or cookie."""

    id: str = Field(description="The session id (the token's sid)")
    created_at: datetime = Field(description="When this session signed in")
    last_seen_at: datetime = Field(description="Last re-check (about every 5 minutes in use)")
    ip: str | None
    user_agent: str | None = Field(description="The browser's user agent, cut to 200 characters")
    status: Literal["active", "expired", "ended"] = Field(
        description="ended: signed out (here, everywhere, password change or an admin); "
        "expired: not seen for SESSION_IDLE_HOURS"
    )
    current: bool = Field(description="The session making this request")


class UserSessionList(BaseModel):
    items: list[UserSession]


def document_infos(rows: list[dict], documents: list[CaseDocument]) -> list[DocumentInfo]:
    """DB rows joined with intake's view of each file (type, pages), never its text."""
    by_file = {d.file: d for d in documents}
    out = []
    for r in rows:
        d = by_file.get(r["name"])
        out.append(
            DocumentInfo(
                id=r["id"],
                name=r["name"],
                original_name=r["original_name"],
                content_type=r["content_type"],
                size=r["size"],
                doc_type=d.doc_type.value if d else None,
                page_count=d.page_count if d else None,
                is_scan=d.is_scan if d else None,
            )
        )
    return out
