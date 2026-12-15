"""Database tables (see docs/REFACTOR_PLAN.md section 9)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, TypeDecorator, UniqueConstraint, case
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def now() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


# --- application status machine -------------------------------------------------
# job-level "decision" statuses mirror the columns of the old jobs.tsv so the
# table view keeps working; application.status tracks the pipeline.
# An application in one of these has gone out. The one definition: what closes its cards (lifecycle), locks its draft
# (drafts), counts as "applied at this employer" (auth) and is recorded as a change worth settling (db) all read it here.
SENT = ("submitted", "confirmed", "assessment", "interview", "offer", "rejected")
RANK = {status: n for n, status in enumerate(SENT, 1)}       # how far along a sent application is
# Submit was pressed and no page said "received". Whether the application went out is not known: it is not a sent one
# (nothing shows it), and it is not one to fill in again either (that would be a second application if the first went
# through). It waits for what settles it - the confirmation mail, or the applicant's word.
UNKNOWN = "submit_unknown"
class Said(TypeDecorator):
    """Text the program wrote: a message keeps its key (say.py), so that it is read in whatever language it is shown in;
    any other text is kept as it is."""

    impl = Text
    cache_ok = True

    def process_bind_param(self, value: Any, dialect: Any) -> Any:  # noqa: ARG002
        from .say import keep

        return keep(value)

    def process_result_value(self, value: Any, dialect: Any) -> Any:  # noqa: ARG002
        from .say import kept

        return kept(value)


class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String, primary_key=True)
    value: Mapped[str] = mapped_column(Text)


class CareerFollow(Base):
    __tablename__ = "career_follows"
    employer: Mapped[str] = mapped_column(String, primary_key=True)
    generation: Mapped[str] = mapped_column(String, unique=True)
    revision: Mapped[str] = mapped_column(String)
    sites: Mapped[list] = mapped_column(JSON)
    upgraded: Mapped[bool] = mapped_column(Boolean, default=False)


class CareerBatch(Base):
    __tablename__ = "career_batches"
    __table_args__ = (UniqueConstraint("generation", "operation", "request_id"), {"sqlite_autoincrement": True})
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    generation: Mapped[str] = mapped_column(String, index=True)
    revision: Mapped[str] = mapped_column(String)
    operation: Mapped[str] = mapped_column(String)
    request_id: Mapped[str] = mapped_column(String)
    site_id: Mapped[str | None] = mapped_column(String)
    task_id: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String, default="queued")
    results: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class Job(Base):
    __tablename__ = "jobs"
    career_evidence: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    career_pending: Mapped[str | None] = mapped_column(String, nullable=True)
    career_pairs: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    @hybrid_property
    def review_reason(self) -> str | None:
        """Why the posting is pending. A hint shown to the applicant; it holds nothing up (D-20261213-careers-hints)."""
        return self.career_pending or None

    @review_reason.inplace.expression
    @classmethod
    def _review_reason_expression(cls):
        return case((cls.career_pending.is_not(None), cls.career_pending))

    __table_args__ = (UniqueConstraint("source", "source_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source: Mapped[str] = mapped_column(String)  # pdportal | greenhouse | lever | ashby | workday | manual
    source_id: Mapped[str] = mapped_column(String)
    company: Mapped[str] = mapped_column(String, default="")
    title: Mapped[str] = mapped_column(String, default="")
    direction: Mapped[str] = mapped_column(String, default="")
    term: Mapped[str] = mapped_column(String, default="")
    months: Mapped[str] = mapped_column(String, default="")
    salary: Mapped[str] = mapped_column(String, default="")
    work_type: Mapped[str] = mapped_column(String, default="")
    location: Mapped[str] = mapped_column(String, default="")
    deadline: Mapped[str] = mapped_column(String, default="")  # "YYYY-MM-DD HH:MM" local, as posted
    channel: Mapped[str] = mapped_column(String, default="")  # PD Portal | employer site
    apply_url: Mapped[str] = mapped_column(String, default="")
    ats: Mapped[str] = mapped_column(String, default="")
    tenant: Mapped[str] = mapped_column(String, default="")
    docs_required: Mapped[str] = mapped_column(String, default="")
    jd_text: Mapped[str] = mapped_column(Text, default="")
    # "" when jd_text is the posting as its source gave it; "summary" when the source gave only a summary; "cut" when
    # the text was longer than is kept; "whole" when it was read from the posting's own page (fulltext.py)
    jd_partial: Mapped[str] = mapped_column(String, default="")
    summary: Mapped[str] = mapped_column(Text, default="")
    brief: Mapped[str] = mapped_column(Text, default="")  # detailed Markdown overview written when the job is scored
    duplicate_of: Mapped[int | None] = mapped_column(Integer, nullable=True)  # id of the job this is another listing of (see discover.link_duplicates)
    posted: Mapped[str] = mapped_column(String, default="")  # YYYY-MM-DD when the source says
    archived_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)  # set when the posting's story is over (see discover.archive_old)
    status: Mapped[str] = mapped_column(String, default="new")
    online: Mapped[int] = mapped_column(Integer, default=1)
    score: Mapped[float | None] = mapped_column(Float, nullable=True)
    score_reason: Mapped[str] = mapped_column(Text, default="")
    exclusion: Mapped[str] = mapped_column(String, default="")  # hard-exclusion rule hit, if any
    note: Mapped[str] = mapped_column(Text, default="")
    first_seen: Mapped[datetime] = mapped_column(DateTime, default=now)
    last_seen: Mapped[datetime] = mapped_column(DateTime, default=now)
    # when a reading of its own listing first did not show it (cleared when one shows it again) - see discover.upsert
    missed_since: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # fields the applicant corrected ({field: what the source says now}): a scan does not write over them (discover.upsert)
    edited: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)

    application: Mapped["Application | None"] = relationship(back_populates="job", uselist=False)


class Application(Base):
    __tablename__ = "applications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id"), unique=True)
    status: Mapped[str] = mapped_column(String, default="recon")
    channel: Mapped[str] = mapped_column(String, default="")
    auto_approved: Mapped[int] = mapped_column(Integer, default=0)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)  # {text, url, screenshot, mail_id}
    last_event: Mapped[str] = mapped_column(Said, default="")
    detail: Mapped[str] = mapped_column(Text, default="")  # human-readable history line
    note: Mapped[str] = mapped_column(Text, default="")  # the applicant's own note, for them only
    archived_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)  # put away by the applicant (applications page)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)

    recruitment_end: Mapped[str | None] = mapped_column(String, nullable=True)
    recruitment_end_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    job: Mapped[Job] = relationship(back_populates="application")
    drafts: Mapped[list["Draft"]] = relationship(back_populates="application", order_by="Draft.version")


class VerificationRecovery(Base):
    __tablename__ = "verification_recovery"

    application_id: Mapped[int] = mapped_column(ForeignKey("applications.id"), primary_key=True)
    generation: Mapped[int] = mapped_column(Integer, default=0)
    phase: Mapped[str] = mapped_column(String)
    state: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class RecruitmentRound(Base):
    """A confirmed or historically evidenced hiring activity with a stable identity."""
    __tablename__ = "recruitment_rounds"
    __table_args__ = (
        UniqueConstraint("application_id", "migration_key"),
        Index("ix_recruitment_rounds_application", "application_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    application_id: Mapped[int] = mapped_column(ForeignKey("applications.id"))
    type: Mapped[str] = mapped_column(String)
    name: Mapped[str] = mapped_column(String, default="")
    round_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    number_source: Mapped[str | None] = mapped_column(String, nullable=True)
    sequence: Mapped[int | None] = mapped_column(Integer, nullable=True)
    priority: Mapped[int] = mapped_column(Integer, default=0)
    execution_status: Mapped[str] = mapped_column(String, default="unknown")
    outcome: Mapped[str] = mapped_column(String, default="unknown")
    assessment_availability: Mapped[str] = mapped_column(String, default="unknown")
    application_inactive: Mapped[bool] = mapped_column(Boolean, default=False)
    invited_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    outcome_recorded_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    user_edited_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    source: Mapped[str] = mapped_column(String, default="user")
    note: Mapped[str] = mapped_column(Text, default="")
    migration_key: Mapped[str | None] = mapped_column(String, nullable=True)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)
    __mapper_args__ = {"version_id_col": revision}


class RecruitmentAudit(Base):
    __tablename__ = "recruitment_audit"
    __table_args__ = (Index("ix_recruitment_audit_round", "round_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    round_id: Mapped[int] = mapped_column(ForeignKey("recruitment_rounds.id"))
    at: Mapped[datetime] = mapped_column(DateTime, default=now)
    source: Mapped[str] = mapped_column(String)
    change: Mapped[str] = mapped_column(String)
    source_mail_id: Mapped[str | None] = mapped_column(String, nullable=True)
    before: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    after: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class Draft(Base):
    __tablename__ = "drafts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    application_id: Mapped[int] = mapped_column(ForeignKey("applications.id"))
    version: Mapped[int] = mapped_column(Integer, default=1)
    schema: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)  # FormSchema
    answers: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    unresolved: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    materials: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    plan: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)  # execution steps
    notes: Mapped[list[str]] = mapped_column(JSON, default=list)
    review_status: Mapped[str] = mapped_column(String, default="pending")  # pending|approved|rejected|superseded
    auto_approve_check: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    application: Mapped[Application] = relationship(back_populates="drafts")
    comments: Mapped[list["DraftComment"]] = relationship(back_populates="draft")


class DraftComment(Base):
    __tablename__ = "draft_comments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    draft_id: Mapped[int] = mapped_column(ForeignKey("drafts.id"))
    comment: Mapped[str] = mapped_column(Text)
    result: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)

    draft: Mapped[Draft] = relationship(back_populates="comments")


class Account(Base):
    __tablename__ = "accounts"

    tenant_key: Mapped[str] = mapped_column(String, primary_key=True)  # e.g. workday:altera.wd1
    ats: Mapped[str] = mapped_column(String, default="")
    host: Mapped[str] = mapped_column(String, default="")
    login_email: Mapped[str] = mapped_column(String, default="")
    has_password: Mapped[int] = mapped_column(Integer, default=0)  # the password itself is in the OS keyring
    status: Mapped[str] = mapped_column(String, default="unknown")  # ok|pending|locked|needs_human|unknown
    created_by: Mapped[str] = mapped_column(String, default="")  # agent|takeover|manual|chrome_csv
    last_login_ok: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[str] = mapped_column(Text, default="")
    fail_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class AnswerCache(Base):
    __tablename__ = "answer_cache"
    __table_args__ = (UniqueConstraint("ats", "question_key", "options_hash"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ats: Mapped[str] = mapped_column(String)
    question_key: Mapped[str] = mapped_column(String)  # normalised question text
    options_hash: Mapped[str] = mapped_column(String, default="")
    answer: Mapped[Any] = mapped_column(JSON)
    basis: Mapped[str] = mapped_column(Text, default="")
    sensitive: Mapped[int] = mapped_column(Integer, default=0)
    confirmed_by_user: Mapped[int] = mapped_column(Integer, default=0)
    origin: Mapped[str] = mapped_column(String, default="")  # on a row kept for a whole system: the employer whose form it was last given on
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class MailEvent(Base):
    __tablename__ = "mail_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    message_id: Mapped[str] = mapped_column(String, unique=True)
    sender: Mapped[str] = mapped_column(String, default="")
    subject: Mapped[str] = mapped_column(String, default="")
    received_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    category: Mapped[str] = mapped_column(String, default="")  # confirmation|rejection|interview|assessment|info_request|other
    asks: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)  # what it asks of the applicant: {action, due, due_text} as the mail states it
    thread_id: Mapped[str] = mapped_column(String, default="")  # the conversation it is in (mailbox.Message.thread): a later mail in it is about the same application
    linked_by: Mapped[str] = mapped_column(String, default="")  # who said which application it is about: "" the program, "site" the employer's list, "user"
    event: Mapped[str] = mapped_column(String, default="new")  # what the mail says about it: new|changed|reminder|cancelled (mail.EVENTS)
    application_id: Mapped[int | None] = mapped_column(ForeignKey("applications.id"), nullable=True)
    round_id: Mapped[int | None] = mapped_column(ForeignKey("recruitment_rounds.id"), nullable=True)
    recruitment_signal: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    company_guess: Mapped[str] = mapped_column(String, default="")
    summary: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    # What the mail itself says about who wrote it and about whom (mail_cases.MailFacts, checked against its text): the
    # sender's organisation and role, the employers, identifiers and third parties it names, what it says comes next.
    # None for a mail read before case files.
    facts: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    # How the mail came to its application, or why it did not (mail_cases.Association.to_json): the key or the model's
    # quoted evidence, and the ranked candidates with their reasons - what the "which application is this?" card shows.
    placement: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)


class MailCaseEntry(Base):
    """One thing an application's case file knows (mail_cases.py): an address or domain that wrote about it, a thread,
    an identifier it was given, a third party its mails name with that party's role, what it waits for. Learned from the
    mails placed on it and from the applicant's own corrections; the application's own record (employer, posting number,
    the form it was made on) is read live and not kept here."""

    __tablename__ = "mail_case_entries"
    __table_args__ = (UniqueConstraint("application_id", "kind", "value"), Index("ix_mail_case_entries_key", "kind", "value"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    application_id: Mapped[int] = mapped_column(ForeignKey("applications.id"))
    kind: Mapped[str] = mapped_column(String)            # mail_cases.KINDS
    value: Mapped[str] = mapped_column(String)           # normalised, what lookups compare
    label: Mapped[str] = mapped_column(String, default="")    # as the mail wrote it (a name, an address)
    role: Mapped[str] = mapped_column(String, default="")     # the sender's role, or what a third party does for the application
    detail: Mapped[str] = mapped_column(Text, default="")     # a verbatim quote it was learned from (third parties, what it waits for)
    source: Mapped[str] = mapped_column(String, default="mail")   # mail | user | application
    source_mail_id: Mapped[str | None] = mapped_column(String, nullable=True)
    seen_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)   # when the mail it came from was received (replay: as of)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)   # a wait that is over: the party it waited for wrote
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class Task(Base):
    __tablename__ = "tasks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String)  # discover|score|apply|tailor|mail|site_status|profile_init (and, in the history, the kinds of earlier versions)
    status: Mapped[str] = mapped_column(String, default="queued")  # queued|running|done|failed|waiting_human|cancelled
    ref: Mapped[str] = mapped_column(String, default="")  # e.g. "job:12", "draft:4"
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    result: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str] = mapped_column(Text, default="")
    priority: Mapped[int] = mapped_column(Integer, default=100)  # lower runs first
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    due_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)  # not before this time (a retry, a later look); None: as soon as its turn comes
    stages: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON, nullable=True)  # [{stage, at}] the task went through (None on tasks from before this was kept)


class Run(Base):
    __tablename__ = "runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[int | None] = mapped_column(ForeignKey("tasks.id"), nullable=True)
    kind: Mapped[str] = mapped_column(String)  # recon|execute|agent
    ref: Mapped[str] = mapped_column(String, default="")
    ats: Mapped[str] = mapped_column(String, default="")
    ok: Mapped[int] = mapped_column(Integer, default=0)
    steps: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    spans: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON, nullable=True)      # where the time went (timing.py)
    site: Mapped[str | None] = mapped_column(String, nullable=True)                       # the site the form is on (a plan and notes are per site)
    learned: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)                # (earlier versions: what had been learned that was in force)
    llm_calls: Mapped[int] = mapped_column(Integer, default=0)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    human_interventions: Mapped[int] = mapped_column(Integer, default=0)
    dir: Mapped[str] = mapped_column(String, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class LLMRequest(Base):
    """One request to an AI service: who asked, what it used, what it cost (see metering.py)."""

    __tablename__ = "llm_requests"
    __table_args__ = (Index("ix_llm_requests_started", "started_at"), Index("ix_llm_requests_task", "task_id"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    request_id: Mapped[str] = mapped_column(String)                      # ours, unique per row
    call_id: Mapped[str] = mapped_column(String, default="")             # one llm.text / json / agent: its requests and retries share it
    attempt: Mapped[int] = mapped_column(Integer, default=0)             # 0 = the service in use; 1.. = a backup tried after it failed
    started_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    provider: Mapped[str] = mapped_column(String, default="")
    model: Mapped[str] = mapped_column(String, default="")
    billing: Mapped[str] = mapped_column(String, default="unknown")      # subscription | metered | local | unknown
    kind: Mapped[str] = mapped_column(String, default="")                # text | json | agent
    feature: Mapped[str] = mapped_column(String, default="")             # which part of the program asked (metering.FEATURES)
    task_id: Mapped[int | None] = mapped_column(ForeignKey("tasks.id"), nullable=True)   # the workflow execution
    workflow: Mapped[str] = mapped_column(String, default="")            # that task's kind
    ref: Mapped[str] = mapped_column(String, default="")
    job_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    application_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String, default="ok")            # ok | error | refused | timeout | rate_limited | unavailable | unknown
    error_type: Mapped[str] = mapped_column(String, default="")
    error: Mapped[str] = mapped_column(Text, default="")
    turns: Mapped[int] = mapped_column(Integer, default=1)               # model turns inside this request (subscription command lines run several)
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)        # prompt tokens neither read from nor written to a cache
    cache_read_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cache_write_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)       # reasoning included
    reasoning_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)    # part of output_tokens
    detail: Mapped[str] = mapped_column(String, default="full")          # full | no_cache_split | none (the service reported no usage)
    cost_micros: Mapped[int | None] = mapped_column(Integer, nullable=True)         # millionths of `currency`; None = cannot be told
    currency: Mapped[str] = mapped_column(String, default="USD")
    cost_source: Mapped[str] = mapped_column(String, default="")         # provider (the service reported it) | list_price | user_price | ""
    pricing_version: Mapped[str] = mapped_column(String, default="")
    provider_request_id: Mapped[str] = mapped_column(String, default="")
    raw: Mapped[Any] = mapped_column(JSON, nullable=True)                # the usage exactly as the service reported it
    source: Mapped[str] = mapped_column(String, default="live")          # live | legacy (a per-task total from before requests were recorded)


class Site(Base):
    """What the program knows about one site (sites.py is the only way to it)."""

    __tablename__ = "sites"

    key: Mapped[str] = mapped_column(String, primary_key=True)          # "generic:careers.acme.com", "workday:acme.wd1", "idp:google"
    same_as: Mapped[str] = mapped_column(String, default="")            # the site whose sign-in this one uses
    facts: Mapped[dict] = mapped_column(JSON, default=dict)             # sso_offered, needs_window, session_browser, sign_in_hosts, second_factor (sites.FACTS)
    notes: Mapped[list] = mapped_column(JSON, default=list)             # [{"at": "2026-11-17", "text": ...}], newest first
    steps: Mapped[dict] = mapped_column(JSON, default=dict)             # (earlier versions: the steps of its form)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class ApplicationEvent(Base):
    """Every change of an application's status, with the time. The status alone only says where an application is now;
    this says where it has been (an interview before a rejection)."""

    __tablename__ = "application_events"
    __table_args__ = (Index("ix_application_events_app", "application_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    application_id: Mapped[int] = mapped_column(ForeignKey("applications.id"))
    at: Mapped[datetime] = mapped_column(DateTime, default=now)
    old: Mapped[str] = mapped_column(String, default="")
    new: Mapped[str] = mapped_column(String, default="")
    source: Mapped[str] = mapped_column(String, default="")  # who said so: run | mail | site | user | draft | resume | recover
    note: Mapped[str] = mapped_column(String, default="")    # what the applicant wrote when they put the record right


class Contact(Base):
    """Someone the user knows at an employer (referrals, conversations, follow-ups). The user's own notes; never contacted by the program."""

    __tablename__ = "contacts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String)
    company: Mapped[str] = mapped_column(String, default="")
    role: Mapped[str] = mapped_column(String, default="")
    relation: Mapped[str] = mapped_column(String, default="")
    how: Mapped[str] = mapped_column(String, default="")       # e-mail, LinkedIn link ...
    status: Mapped[str] = mapped_column(String, default="none")  # none|asked|referred|talked|declined
    follow_up: Mapped[str] = mapped_column(String, default="")  # YYYY-MM-DD
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class Outgoing(Base):
    """A mail the program wrote for the applicant (outbox.py): an application sent by e-mail, a reply to an employer."""
    __tablename__ = "outgoing"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    application_id: Mapped[int | None] = mapped_column(ForeignKey("applications.id"), nullable=True)
    kind: Mapped[str] = mapped_column(String, default="application")  # application | reply
    to: Mapped[str] = mapped_column(String, default="")
    cc: Mapped[str] = mapped_column(String, default="")
    subject: Mapped[str] = mapped_column(String, default="")
    body: Mapped[str] = mapped_column(Text, default="")
    attachments: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)  # [{name, path}]
    in_reply_to: Mapped[str] = mapped_column(String, default="")  # the mailbox's id of the mail this answers
    status: Mapped[str] = mapped_column(String, default="draft")  # draft | sending | sent | failed | discarded
    error: Mapped[str] = mapped_column(Text, default="")
    todo_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # the card that asked for it (a reply)
    message_id: Mapped[str] = mapped_column(String, default="")  # the mailbox's id of the mail once sent: the evidence that it went
    thread_id: Mapped[str] = mapped_column(String, default="")
    sent_from: Mapped[str] = mapped_column(String, default="")
    sent_by: Mapped[str] = mapped_column(String, default="")  # user | auto
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


# An item of the applicant's own calendar ("Interview · Acme" put there by hand or from an email) is a Todo row - its
# date, link and reminders are the same machinery - but it is not a task: it is on the calendar and nowhere on the
# to-do page, in no count of what waits for the applicant. Its reminder is the notice (alarms.py). It used to be a card
# on the to-do page as well; closing that card took the item off the calendar (2026-11-23).
CALENDAR_ONLY = ("note",)
# A follow-up from an employer's mail that is a date on the calendar, not a task: an interview (2026-11-24, the owner:
# "only on the calendar; a notice when it arrives and when it is time"), and an assessment with its deadline (2026-11-25:
# the owner found one as a card with "Done" and asked why it was not like the interview). Done on the calendar like any
# item of it. Documents to send and an offer to answer stay tasks. And one with no date yet stays a task until it has
# one - "book a time", a test whose deadline the mail did not give: on the calendar alone it would be nowhere at all.
EVENT_FOLLOWUPS = ("interview", "assessment")


def calendar_only(kind: str, payload: dict | None = None, due_at: Any = None) -> bool:
    """Is a Todo of this kind (with this payload and date) an item of the calendar alone - not a task on the to-do
    page? A follow-up is by what it is about (its category), as the calendar names it, and only once it has a date."""
    return kind in CALENDAR_ONLY or (not (payload or {}).get("tracking_only") and kind == "followup" and str((payload or {}).get("category") or "") in EVENT_FOLLOWUPS and due_at is not None)


class Todo(Base):
    __tablename__ = "todos"

    @staticmethod
    def a_task() -> Any:
        """SQL: a Todo that is a task (on the to-do page, in its counts) - not an item of the calendar alone."""
        from sqlalchemy import and_, func, not_, or_

        # (coalesce: a payload without a category gives NULL, and NOT NULL would leave the row out)
        category = func.coalesce(Todo.payload["category"].as_string(), "")
        tracking = func.coalesce(Todo.payload["tracking_only"].as_boolean(), False)
        return not_(or_(Todo.kind.in_(CALENDAR_ONLY),
                        and_(Todo.kind == "followup", not_(tracking), category.in_(EVENT_FOLLOWUPS), Todo.due_at.isnot(None))))

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String)  # takeover|answer|submit|failed|blocked|config|mail_unmatched|followup (and, in the history, the kinds of earlier versions)
    ref: Mapped[str] = mapped_column(String, default="")
    title: Mapped[str] = mapped_column(Said, default="")
    body: Mapped[str] = mapped_column(Said, default="")
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String, default="open")  # open|done|dismissed
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    done_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    due_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)           # when it is for (local time): an interview, an assessment's deadline
    round_id: Mapped[int | None] = mapped_column(ForeignKey("recruitment_rounds.id"), nullable=True)
    snoozed_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)    # put off by the applicant: shown again from then (local time)


class Notification(Base):
    __tablename__ = "notifications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    category: Mapped[str] = mapped_column(String)  # task_started|todo|status_update|task_result
    text: Mapped[str] = mapped_column(Text)
    ref: Mapped[str] = mapped_column(String, default="")
    sent: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str] = mapped_column(Text, default="")
    held: Mapped[int] = mapped_column(Integer, default=0)      # kept back for the quiet hours: goes out when they end
    pushed: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)    # the chat message it went out as, per channel ({"telegram": "123"}): a reply to it is a reply to this
    todo_id: Mapped[int | None] = mapped_column(Integer, nullable=True)           # the card it is about, when it is about one
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class ProfileVersion(Base):
    __tablename__ = "profile_versions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    doc: Mapped[str] = mapped_column(String, default="profile")  # profile|scoring
    content: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String, default="user")  # user|agent|init
    note: Mapped[str] = mapped_column(Said, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class Document(Base):
    """Uploaded or generated files: résumés, transcripts, cover letters."""

    __tablename__ = "documents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String)  # resume_site|resume_portal|transcript|cover_letter|cl_template|cl_example|source|other
    name: Mapped[str] = mapped_column(String)
    path: Mapped[str] = mapped_column(String)
    active: Mapped[int] = mapped_column(Integer, default=1)
    job_id: Mapped[int | None] = mapped_column(ForeignKey("jobs.id"), nullable=True)
    meta: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class DriverStat(Base):
    __tablename__ = "driver_stats"

    ats: Mapped[str] = mapped_column(String, primary_key=True)
    recon_ok: Mapped[int] = mapped_column(Integer, default=0)
    recon_fail: Mapped[int] = mapped_column(Integer, default=0)
    exec_ok: Mapped[int] = mapped_column(Integer, default=0)
    exec_fail: Mapped[int] = mapped_column(Integer, default=0)
    consecutive_submits: Mapped[int] = mapped_column(Integer, default=0)


# --- an application's status has one way in --------------------------------------------------------------------------
#
# Where an application stands is written through lifecycle.move, and the rule it keeps is kept here, at the attribute
# itself, so that no writer can go round it: an application that has gone out (SENT) only moves forward. A run that ends
# late does not take "confirmed" back to "failed"; a draft that is rebuilt does not take "interview" back to "being
# read". The two things that may go back say so (lifecycle.move(..., back=True)): the applicant correcting the record,
# and a mail that calls off the stage the application stands at.
#
# The same holds for an application whose submission has an unknown outcome (UNKNOWN): Submit was pressed, and it may
# be with the employer. It goes on to a sent stage when something shows it was received; it goes anywhere else - back
# to being read, drafted, approved, filled - only on the applicant's word that it was not sent (``not_sent=True``) or
# their correction of the record. A task that was still queued, a card that offered "try again", an answer changed in
# the draft: none of them is that word, and each of them used to be a way to a second application.

def _guard_status(target: Any, value: Any, oldvalue: Any, initiator: Any) -> Any:
    old = oldvalue if isinstance(oldvalue, str) else ""
    if not old or value == old:
        return value
    moving = target.__dict__.get("_moving")
    if moving is None:
        _direct_write(target, old, value)
    if old in SENT and not (value in SENT and RANK[value] >= RANK[old]) and not (moving or {}).get("back"):
        import logging

        logging.getLogger("autoapply.lifecycle").info("application %s stays %s: %s does not take a sent application back", getattr(target, "id", "?"), old, value)
        return old
    if old == UNKNOWN and value not in SENT and not ((moving or {}).get("back") or (moving or {}).get("not_sent")):
        import logging

        logging.getLogger("autoapply.lifecycle").info("application %s stays %s: only the applicant's word that it was not sent takes it to %s", getattr(target, "id", "?"), old, value)
        return old
    return value


def _direct_write(target: Any, old: str, value: Any) -> None:
    """A status written without lifecycle.move, by the program's own code: a mistake in the program. It is said (and in
    the tests it stops the run); the rule above is applied to it all the same. A test that sets a scene up by writing a
    status itself is not the program."""
    import logging
    import os
    import sys

    f = sys._getframe(2)
    here = os.path.dirname(os.path.abspath(__file__))
    while f is not None and ("sqlalchemy" in f.f_code.co_filename or f.f_code.co_filename == __file__):
        f = f.f_back
    if f is None or not os.path.abspath(f.f_code.co_filename).startswith(here):
        return
    where = f"{os.path.basename(f.f_code.co_filename)}:{f.f_lineno}"
    if os.environ.get("AUTOAPPLY_STRICT_STATUS"):
        raise AssertionError(f"{where} writes an application's status directly ({old} -> {value}); use lifecycle.move")
    logging.getLogger("autoapply.lifecycle").error("%s writes an application's status directly (%s -> %s); use lifecycle.move", where, old, value)


from sqlalchemy import event as _event  # noqa: E402

_event.listen(Application.status, "set", _guard_status, retval=True, active_history=True)


class ApplicationBudget(Base):
    __tablename__ = "application_budgets"
    application_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ledger: Mapped[dict] = mapped_column(JSON)


class TaskExecution(Base):
    """Durable ownership and last known progress of a claimed task."""
    __tablename__ = "task_executions"

    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id"), primary_key=True)
    generation: Mapped[int] = mapped_column(Integer)
    worker: Mapped[str] = mapped_column(String)
    heartbeat: Mapped[datetime] = mapped_column(DateTime)
    checkpoint: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class Alarm(Base):
    """A reminder of one dated item (alarms.py): how long before it, and for which time of the item it was sent - an
    item that is moved is reminded of again, at its new time."""

    __tablename__ = "alarms"
    __table_args__ = (Index("ix_alarms_item", "item"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    item: Mapped[str] = mapped_column(String)                     # the calendar item: "todo:12" | "job:5" (agenda.py)
    before: Mapped[int] = mapped_column(Integer, default=0)       # minutes before it; for a whole day: days before, at the morning hour
    sent_for: Mapped[str] = mapped_column(String, default="")     # the item's time it was sent for ("" not yet)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    by: Mapped[str] = mapped_column(String, default="default")    # default (of its kind) | user
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


# --- preparation for a hiring round (prep/) ----------------------------------------------------------------------------
#
# An assessment or an interview the applicant was invited to becomes a preparation session: what is publicly known about
# that round (claims, each with the source it came from), material written for it, practice answers with their feedback,
# and - after the round - the applicant's own debrief, kept for the next similar round. The constants these columns take
# their values from are in prep/__init__.py. The new tables are made at start by db.init_db (create_all makes a table an
# existing database does not have yet, with its indexes).

class PrepSession(Base):
    """One hiring round being prepared for (prep/sessions.py)."""

    __tablename__ = "prep_sessions"
    __table_args__ = (Index("ix_prep_sessions_todo", "todo_id"), Index("ix_prep_sessions_application", "application_id"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # what makes it the same session when it is asked for again: "todo:<id>" (a calendar item), "mail:<message_id>",
    # "application:<id>:<stage>" (an application's round with no calendar item), "manual:<uuid>" (entered by hand)
    key: Mapped[str] = mapped_column(String, unique=True)
    application_id: Mapped[int | None] = mapped_column(ForeignKey("applications.id", ondelete="SET NULL"), nullable=True)
    round_id: Mapped[int | None] = mapped_column(ForeignKey("recruitment_rounds.id"), nullable=True)
    todo_id: Mapped[int | None] = mapped_column(Integer, nullable=True)            # the calendar item: a followup Todo (interview / assessment)
    message_id: Mapped[str | None] = mapped_column(String, nullable=True)          # the invitation (MailEvent.message_id), when known
    company: Mapped[str] = mapped_column(String, default="")
    role: Mapped[str] = mapped_column(String, default="")
    stage: Mapped[str] = mapped_column(String, default="other")                   # prep.STAGES
    components: Mapped[list[str]] = mapped_column(JSON, default=list)             # prep.COMPONENTS: what the round is thought to test ([] = not known)
    role_family: Mapped[str] = mapped_column(String, default="general")           # prep.ROLE_FAMILIES
    level: Mapped[str] = mapped_column(String, default="unknown")                 # prep.LEVELS
    # when the round is (local time, as Todo.due_at). A session of a calendar item reads the item's date instead (a moved
    # interview shows its new date); this is the date of a session without one, and the item's date when it was made.
    due_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    date_only: Mapped[bool] = mapped_column(Boolean, default=False)               # a day, no time
    status: Mapped[str] = mapped_column(String, default="active")                 # active | to_review | done | archived
    budget_minutes: Mapped[int] = mapped_column(Integer, default=60)              # the time the applicant has to prepare: the plan fits in it
    notes: Mapped[str] = mapped_column(Text, default="")                          # the applicant's own notes before the round
    plan: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)        # [{id, title, why, minutes, artifact_id, done}]
    # the research of the round: {state: none|queued|running|done|failed|cancelled, mode, provider, started_at, finished_at,
    # error, steps: [{at, text}], queries: [...], unknown: [...], task_id}
    research: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    # what the research adds up to, written from the claims only: {made_at, from_claims, overview, components, unknown}
    assessment: Mapped[dict[str, Any] | None] = mapped_column(JSON, default=dict)
    # how far the applicant got, per piece (by the id of its first version, stable across versions):
    # {study: {<root>: {sections, done, at}}, checklists: {<root>: {checked, extra, done, history}}, assist: {<key>: [...]}}
    progress: Mapped[dict[str, Any] | None] = mapped_column(JSON, default=dict)
    languages: Mapped[dict[str, Any] | None] = mapped_column(JSON, default=dict)     # {study, practice}: "" = the setting's
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class PrepSource(Base):
    """A page a session's research found: what it is, whether the program could read it, and what it read."""

    __tablename__ = "prep_sources"
    __table_args__ = (Index("ix_prep_sources_session", "session_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("prep_sessions.id", ondelete="CASCADE"))
    url: Mapped[str] = mapped_column(String, default="")                          # as the search gave it
    final_url: Mapped[str] = mapped_column(String, default="")                    # where it led after redirects
    title: Mapped[str] = mapped_column(String, default="")
    kind: Mapped[str] = mapped_column(String, default="other")                    # employer | platform | candidate | guide | other
    read: Mapped[str] = mapped_column(String, default="search_only")              # ok | blocked | search_only | error | user_provided
    access: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)             # latest retrieval, with the search snippet if one was seen
    fetched_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    published: Mapped[str] = mapped_column(Text, default="")                      # its date, as found on the page
    excerpt: Mapped[str] = mapped_column(Text, default="")                        # what was read (at most ~4000 characters)
    fingerprint: Mapped[str] = mapped_column(String, default="")                  # sha256 of its normalised text: reposts of one report group together


class PrepClaim(Base):
    """One thing said about the round, with how sure it is and where it was said. Nothing is dropped for being
    unverifiable: it is shown as such."""

    __tablename__ = "prep_claims"
    __table_args__ = (Index("ix_prep_claims_session", "session_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("prep_sessions.id", ondelete="CASCADE"))
    topic: Mapped[str] = mapped_column(String, default="")                        # what it is about ("format", "duration", "coding" ...)
    statement: Mapped[str] = mapped_column(Text, default="")
    # confirmed: the employer or the platform says so about this round (the invitation counts); reported: candidates say
    # so; inferred: worked out (from what - in the statement); unknown: looked for and not found
    status: Mapped[str] = mapped_column(String, default="reported")
    source_id: Mapped[int | None] = mapped_column(ForeignKey("prep_sources.id", ondelete="SET NULL"), nullable=True)
    quote: Mapped[str] = mapped_column(Text, default="")                          # copied from the source; empty rather than made up
    verified: Mapped[bool] = mapped_column(Boolean, default=False)                # the quote was found in the page the program itself read
    evidence_kind: Mapped[str] = mapped_column(String, default="")                 # search_snippet | user_provided, when the page was not the evidence
    scope: Mapped[str] = mapped_column(Text, default="")                          # the year / region / role it applies to
    said_on: Mapped[str] = mapped_column(String, default="")                      # the date it was said, as found
    correction: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)   # the applicant's: {statement, status, reason, at}; the original is kept
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class PrepArtifact(Base):
    """A piece of preparation material that can be opened and learned from on its own. An edit or a regeneration is a
    new version; the one before is kept (replaces_id) and is no longer the current one."""

    __tablename__ = "prep_artifacts"
    __table_args__ = (Index("ix_prep_artifacts_session", "session_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("prep_sessions.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String, default="brief")                    # brief | review | questions | deep_dive | va_guide | ask_back | checklist
    title: Mapped[str] = mapped_column(String, default="")
    objective: Mapped[str] = mapped_column(Text, default="")                      # what it is for (the applicant may say)
    body: Mapped[str] = mapped_column(Text, default="")                           # Markdown
    answers: Mapped[str] = mapped_column(Text, default="")                        # Markdown, kept apart: shown only once revealed
    version: Mapped[int] = mapped_column(Integer, default=1)
    replaces_id: Mapped[int | None] = mapped_column(Integer, nullable=True)       # the version before this one
    current: Mapped[bool] = mapped_column(Boolean, default=True)
    by: Mapped[str] = mapped_column(String, default="model")                      # model | user
    basis: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)             # what it was made from: {claims: [ids], materials: [names]}
    revealed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    # typed content (prep/content.py). A row from before has ctype "" (a Markdown document in body / answers) and keeps it.
    ctype: Mapped[str] = mapped_column(String, default="")                        # prep.content.CTYPES ("" = legacy_document)
    schema_version: Mapped[int] = mapped_column(Integer, default=0)               # 0: legacy; typed content starts at 1
    summary: Mapped[str] = mapped_column(Text, default="")
    objectives: Mapped[list[str] | None] = mapped_column(JSON, default=list)
    content: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)   # never the solutions of questions (prep_questions.solution)
    minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    language: Mapped[str] = mapped_column(String, default="")
    component: Mapped[str] = mapped_column(String, default="")                    # the key of a component of the assessment synthesis
    shared: Mapped[bool] = mapped_column(Boolean, default=False)                  # general knowledge, not about this employer


class PrepQuestion(Base):
    """A practice question with an identity. A change is a new row of the same ``key`` (the family); an answer keeps the
    exact id it answered, so an edit never changes what an old answer was an answer to. ``solution`` stays here and is
    sent to the page only when the practice allows it."""

    __tablename__ = "prep_questions"
    __table_args__ = (Index("ix_prep_questions_session", "session_id"), Index("ix_prep_questions_set", "set_id"), Index("ix_prep_questions_key", "key"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[int | None] = mapped_column(ForeignKey("prep_sessions.id", ondelete="SET NULL"), nullable=True)
    set_id: Mapped[int | None] = mapped_column(Integer, nullable=True)            # the root (first version id) of the set it was made for
    key: Mapped[str] = mapped_column(String, default="")                          # the family: the same across versions
    version: Mapped[int] = mapped_column(Integer, default=1)
    replaces_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    current: Mapped[bool] = mapped_column(Boolean, default=True)
    qtype: Mapped[str] = mapped_column(String, default="open")                    # prep.content.QTYPES
    title: Mapped[str] = mapped_column(String, default="")
    prompt: Mapped[str] = mapped_column(Text, default="")                         # Markdown; may cite claims
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSON, default=dict)    # what the page shows
    solution: Mapped[dict[str, Any] | None] = mapped_column(JSON, default=dict)   # kept back
    difficulty: Mapped[str] = mapped_column(String, default="")
    minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    competencies: Mapped[list[str] | None] = mapped_column(JSON, default=list)
    component: Mapped[str] = mapped_column(String, default="")
    provenance: Mapped[str] = mapped_column(String, default="original")           # prep.content.PROVENANCE
    provenance_note: Mapped[str] = mapped_column(Text, default="")
    language: Mapped[str] = mapped_column(String, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class PrepPractice(Base):
    """One run through a question set: in learning mode each solution shows once answered; a mock is timed and shows
    nothing until it is finished. The question ids are frozen at the start."""

    __tablename__ = "prep_practice"
    __table_args__ = (Index("ix_prep_practice_session", "session_id"), Index("ix_prep_practice_set", "set_id"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("prep_sessions.id", ondelete="CASCADE"))
    set_id: Mapped[int] = mapped_column(Integer)                                  # the root of the set
    mode: Mapped[str] = mapped_column(String, default="learning")                 # learning | mock
    question_ids: Mapped[list[int] | None] = mapped_column(JSON, default=list)
    state: Mapped[str] = mapped_column(String, default="active")                  # active | finished | abandoned
    position: Mapped[int] = mapped_column(Integer, default=0)
    drafts: Mapped[dict[str, Any] | None] = mapped_column(JSON, default=dict)     # {qid: response} not answered yet
    flags: Mapped[list[int] | None] = mapped_column(JSON, default=list)           # marked for review
    seconds_allowed: Mapped[int | None] = mapped_column(Integer, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=now)           # UTC, as every time the program keeps
    deadline_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)


class PrepAttempt(Base):
    """A practice answer, with every evaluation of it (a re-evaluation is added; the earlier ones are kept)."""

    __tablename__ = "prep_attempts"
    __table_args__ = (Index("ix_prep_attempts_session", "session_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("prep_sessions.id", ondelete="CASCADE"))
    artifact_id: Mapped[int | None] = mapped_column(ForeignKey("prep_artifacts.id", ondelete="SET NULL"), nullable=True)
    question: Mapped[str] = mapped_column(Text, default="")
    mode: Mapped[str] = mapped_column(String, default="text")                     # text | timed | va
    seconds_allowed: Mapped[int | None] = mapped_column(Integer, nullable=True)
    seconds_used: Mapped[int | None] = mapped_column(Integer, nullable=True)
    answer: Mapped[str] = mapped_column(Text, default="")
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # the latest: {by: model|self, at, summary, items: [{point, quote, feedback}], limits}
    evaluation: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    evaluations: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)   # every one, newest last
    # an answer to a bank question (kind "question"): the exact question, the practice it was given in, the response as
    # the question type has it, and the program's own score (choice questions only). "custom": the free-text practice.
    kind: Mapped[str] = mapped_column(String, default="custom")
    question_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    practice_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    response: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    score: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)


class PrepExperience(Base):
    """The applicant's debrief of a real round. Given to a later session only once confirmed and marked reusable;
    deleting it or un-ticking reusable takes it out of every later use. It outlives the session it was written in."""

    __tablename__ = "prep_experiences"
    __table_args__ = (Index("ix_prep_experiences_session", "session_id"), Index("ix_prep_experiences_company", "company"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[int | None] = mapped_column(ForeignKey("prep_sessions.id", ondelete="SET NULL"), nullable=True)
    application_id: Mapped[int | None] = mapped_column(ForeignKey("applications.id", ondelete="SET NULL"), nullable=True)
    company: Mapped[str] = mapped_column(String, default="")
    role_family: Mapped[str] = mapped_column(String, default="general")
    stage: Mapped[str] = mapped_column(String, default="other")
    topics: Mapped[list[str]] = mapped_column(JSON, default=list)
    facts: Mapped[str] = mapped_column(Text, default="")                          # what really happened
    feelings: Mapped[str] = mapped_column(Text, default="")
    employer_said: Mapped[str] = mapped_column(Text, default="")                  # what the employer said, and where
    advice: Mapped[str] = mapped_column(Text, default="")                         # for next time
    draft: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)     # the model's draft, not confirmed yet (and what the applicant gave it)
    reusable: Mapped[bool] = mapped_column(Boolean, default=False)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class CandidateStory(Base):
    """Reusable candidate-owned facts, independent of the application that prompted drafting."""

    __tablename__ = "candidate_stories"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String, default="")
    situation: Mapped[str] = mapped_column(Text, default="")
    task: Mapped[str] = mapped_column(Text, default="")
    action: Mapped[str] = mapped_column(Text, default="")
    result: Mapped[str] = mapped_column(Text, default="")
    competencies: Mapped[list[str]] = mapped_column(JSON, default=list)
    sources: Mapped[list[dict[str, str]]] = mapped_column(JSON, default=list)
    question_keys: Mapped[list[str]] = mapped_column(JSON, default=list)
    reusable: Mapped[bool] = mapped_column(Boolean, default=True)
    fingerprint: Mapped[str | None] = mapped_column(String, nullable=True, unique=True)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class PreferenceRevision(Base):
    __tablename__ = "preference_revisions"
    __table_args__ = (UniqueConstraint("scope", "revision"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    scope: Mapped[str] = mapped_column(String, default="")
    revision: Mapped[int] = mapped_column(Integer)
    values_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    origins_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    previous_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class ActionConsent(Base):
    __tablename__ = "action_consents"
    __table_args__ = (UniqueConstraint("action", "revision"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    action: Mapped[str] = mapped_column(String, default="")
    revision: Mapped[int] = mapped_column(Integer)
    choice: Mapped[str] = mapped_column(String, default="")
    origin: Mapped[str] = mapped_column(String, default="")
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class JobDirectionMatch(Base):
    __tablename__ = "job_direction_matches"
    __table_args__ = (UniqueConstraint("job_id", "rules_revision_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[int] = mapped_column(Integer)
    rules_revision_id: Mapped[int] = mapped_column(Integer)
    matched_ids_json: Mapped[list[Any]] = mapped_column(JSON, default=list)
    selected_id: Mapped[str] = mapped_column(String, default="")
    reasons_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class MaterialVersion(Base):
    __tablename__ = "material_versions"
    __table_args__ = (UniqueConstraint("document_id", "revision"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    document_id: Mapped[int] = mapped_column(Integer)
    revision: Mapped[int] = mapped_column(Integer)
    storage_key: Mapped[str] = mapped_column(String, default="")
    sha256: Mapped[str] = mapped_column(String, default="")
    size_bytes: Mapped[int] = mapped_column(Integer)
    format: Mapped[str] = mapped_column(String, default="")
    source_version_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    project_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    capabilities_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    evidence_state: Mapped[str] = mapped_column(String, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class MaterialPermission(Base):
    __tablename__ = "material_permissions"
    __table_args__ = (UniqueConstraint("material_version_id", "revision"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    material_version_id: Mapped[int] = mapped_column(Integer)
    revision: Mapped[int] = mapped_column(Integer)
    roles_json: Mapped[list[Any]] = mapped_column(JSON, default=list)
    allowed_for_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    state: Mapped[str] = mapped_column(String, default="")
    changed_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class FactRevision(Base):
    __tablename__ = "fact_revisions"
    __table_args__ = (UniqueConstraint("fact_key", "revision"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    fact_key: Mapped[str] = mapped_column(String, default="")
    revision: Mapped[int] = mapped_column(Integer)
    project_key: Mapped[str] = mapped_column(String, default="")
    source_kind: Mapped[str] = mapped_column(String, default="")
    source_ref: Mapped[str] = mapped_column(String, default="")
    source_digest: Mapped[str] = mapped_column(String, default="")
    evidence_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    permitted_scope: Mapped[str] = mapped_column(String, default="")
    application_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class MaterialInput(Base):
    __tablename__ = "material_inputs"
    __table_args__ = (UniqueConstraint("request_key"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    request_key: Mapped[str] = mapped_column(String, default="")
    job_id: Mapped[int] = mapped_column(Integer)
    application_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    job_digest: Mapped[str] = mapped_column(String, default="")
    preference_ids_json: Mapped[list[Any]] = mapped_column(JSON, default=list)
    fact_refs_json: Mapped[list[Any]] = mapped_column(JSON, default=list)
    file_refs_json: Mapped[list[Any]] = mapped_column(JSON, default=list)
    consent_ids_json: Mapped[list[Any]] = mapped_column(JSON, default=list)
    constraints_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    renderer_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class ApplicationManifest(Base):
    __tablename__ = "application_manifests"
    __table_args__ = (UniqueConstraint("draft_id", "revision"), UniqueConstraint("outgoing_id", "revision"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    application_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    draft_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    outgoing_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    input_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    revision: Mapped[int] = mapped_column(Integer)
    body_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    items_json: Mapped[list[Any]] = mapped_column(JSON, default=list)
    digest: Mapped[str] = mapped_column(String, default="")
    previous_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class ManifestReview(Base):
    __tablename__ = "manifest_reviews"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    manifest_id: Mapped[int] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String, default="")
    actor: Mapped[str] = mapped_column(String, default="")
    consent_revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    reason_code: Mapped[str] = mapped_column(String, default="")
    recorded_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class DeliveryAttempt(Base):
    __tablename__ = "delivery_attempts"
    __table_args__ = (UniqueConstraint("operation_key", "attempt"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    operation_key: Mapped[str] = mapped_column(String, default="")
    application_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    outgoing_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    manifest_id: Mapped[int] = mapped_column(Integer)
    channel: Mapped[str] = mapped_column(String, default="")
    attempt: Mapped[int] = mapped_column(Integer)
    state: Mapped[str] = mapped_column(String, default="")
    evidence_ref: Mapped[str] = mapped_column(String, default="")
    started_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class RequestReceipt(Base):
    __tablename__ = "request_receipts"
    __table_args__ = (UniqueConstraint("scope", "request_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    scope: Mapped[str] = mapped_column(String, default="")
    request_id: Mapped[str] = mapped_column(String, default="")
    payload_digest: Mapped[str] = mapped_column(String, default="")
    result_ref: Mapped[str] = mapped_column(String, default="")
    status: Mapped[str] = mapped_column(String, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


# A lost confirmation cannot turn a restart into permission to try another channel.
for _subject in ("application_id", "outgoing_id"):
    _owner = getattr(DeliveryAttempt, _subject)
    Index(f"uq_delivery_pending_{_subject}", _owner, unique=True,
          sqlite_where=_owner.is_not(None) & DeliveryAttempt.state.in_(("sending", "unknown")))


class SupplementSheet(Base):
    """One editable set per application. Final submissions retain their own manifest."""
    __tablename__ = "supplement_sheets"

    application_id: Mapped[int] = mapped_column(ForeignKey("applications.id"), primary_key=True)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    items: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    phase: Mapped[str] = mapped_column(String, default="waiting")
    task_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    posting: Mapped[str] = mapped_column(String, default="")
    events: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
