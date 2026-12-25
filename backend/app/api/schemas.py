from __future__ import annotations

import datetime as dt
import re
from datetime import date, datetime
from typing import Annotated, Any, Literal
from uuid import UUID
from zoneinfo import available_timezones

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic_core import PydanticCustomError

from app.modules.drafting.profile import Language, SenderProfile
from app.modules.places.geo import GOVERNORATES
from app.modules.places.sectors import SECTORS
from app.modules.scoring.rules import DEFAULT_WEIGHTS
from app.modules.sourcing.registry import available_sources


class _ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


def _clean(values: list[str], max_items: int = 50) -> list[str]:
    out = []
    for v in values:
        v = v.strip()
        if v and v not in out:
            out.append(v[:100])
    return out[:max_items]


class IcpIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)
    sectors: list[str] = []
    categories: list[str] = []
    governorates: list[str] = []
    localities: list[str] = []
    keywords: list[str] = []
    exclude_keywords: list[str] = []
    sources: list[str] = Field(default_factory=lambda: ["overture", "osm"])
    require_contact: bool = False
    min_score: int = Field(default=0, ge=0, le=100)
    weights: dict[str, float] = {}

    @field_validator("categories", "localities", "keywords", "exclude_keywords")
    @classmethod
    def _strip(cls, v: list[str]) -> list[str]:
        return _clean(v)

    @field_validator("sectors")
    @classmethod
    def _sectors(cls, v: list[str]) -> list[str]:
        bad = [s for s in v if s not in SECTORS]
        if bad:
            raise ValueError(f"unknown sectors: {bad}")
        return _clean(v)

    @field_validator("governorates")
    @classmethod
    def _govs(cls, v: list[str]) -> list[str]:
        v = [g.upper() for g in v]
        bad = [g for g in v if g not in GOVERNORATES]
        if bad:
            raise ValueError(f"unknown governorate codes: {bad}")
        return _clean(v)

    @field_validator("sources")
    @classmethod
    def _sources(cls, v: list[str]) -> list[str]:
        bad = [s for s in v if s not in available_sources()]
        if bad or not v:
            raise ValueError(f"sources must be a non-empty subset of {available_sources()}")
        return _clean(v)

    @field_validator("weights")
    @classmethod
    def _weights(cls, v: dict[str, float]) -> dict[str, float]:
        bad = [k for k in v if k not in DEFAULT_WEIGHTS]
        if bad:
            raise ValueError(f"unknown weight keys: {bad}; allowed {list(DEFAULT_WEIGHTS)}")
        if any(x < 0 for x in v.values()):
            raise ValueError("weights must be >= 0")
        return v


class IcpOut(IcpIn, _ORM):
    id: UUID
    archived: bool
    created_by: str
    created_at: datetime
    updated_at: datetime


class IcpPreview(BaseModel):
    candidates_by_source: dict[str, int]
    total_candidates: int


class LeadListIn(BaseModel):
    icp_id: UUID
    name: str | None = Field(default=None, max_length=120)
    max_leads: int = Field(default=200, ge=1, le=2000)


class JobOut(_ORM):
    id: UUID
    status: str
    attempts: int
    progress: dict[str, Any]
    last_error: str | None


class WebsiteCounts(BaseModel):
    """Company websites of a list, whichever stage read them."""

    found: int
    read: int
    emails: int


class LeadListOut(_ORM):
    id: UUID
    icp_id: UUID
    name: str
    status: str
    max_leads: int
    stats: dict[str, Any]
    error: str | None
    created_by: str
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    job: JobOut | None = None
    counts: dict[str, int] = {}
    websites: WebsiteCounts | None = None  # only when one list is fetched


class ContactOut(_ORM):
    kind: str
    value: str
    label: str | None
    confidence: int
    verification: str
    provenance: list[dict[str, Any]]


class CompanyOut(_ORM):
    id: UUID
    name: str
    domain: str | None
    category: str | None
    sectors: list[str]
    governorate_code: str | None
    locality: str | None
    address: str | None
    lat: float | None
    lon: float | None
    source_refs: list[dict[str, Any]]
    website_summary: str | None = None
    enriched_at: datetime | None


class LeadOut(_ORM):
    id: UUID
    list_id: UUID
    rank: int
    score: int
    rule_score: int
    ai_score: int | None
    ai_reason: str | None
    breakdown: dict[str, Any]
    status: str
    note: str | None
    reviewed_by: str | None
    reviewed_at: datetime | None
    company: CompanyOut
    contacts: list[ContactOut] = []


class LeadPage(BaseModel):
    items: list[LeadOut]
    total: int
    limit: int
    offset: int


LeadStatus = Literal["to_validate", "validated", "rejected"]


class LeadPatch(BaseModel):
    status: LeadStatus | None = None
    note: str | None = Field(default=None, max_length=2000)


class BulkStatus(BaseModel):
    status: LeadStatus
    lead_ids: list[UUID] | None = None
    min_score: int | None = Field(default=None, ge=0, le=100)
    only_status: LeadStatus | None = "to_validate"


DraftStatus = Literal["pending", "draft", "approved", "rejected", "failed", "sending", "sent"]


class SenderProfileOut(SenderProfile):
    missing_fields: list[str]
    ai_provider: str


class DraftBatchIn(BaseModel):
    lead_ids: list[UUID] | None = None  # default: every validated lead of the list
    language: Language | None = None
    instructions: str = Field(default="", max_length=500)


class DraftBatchOut(BaseModel):
    queued: int = 0
    already_drafted: int = 0
    drafted_in_other_list: int = 0
    without_email: int = 0
    over_limit: int = 0


class DraftPatch(BaseModel):
    version: int
    subject: str | None = Field(default=None, max_length=300)
    body: str | None = Field(default=None, max_length=8000)
    to_email: str | None = Field(default=None, max_length=320)


class DraftRegenerate(BaseModel):
    instructions: str = Field(default="", max_length=500)
    language: Language | None = None


class DraftReview(BaseModel):
    decision: Literal["approved", "rejected"]
    version: int


class EmailOption(BaseModel):
    value: str
    label: str | None


class IssueOut(BaseModel):
    code: str
    severity: Literal["block", "warn"]
    detail: str


class FooterOut(BaseModel):
    signature: str
    company: str
    postal_address: str
    source_notice: str
    unsubscribe_label: str


class DraftOut(BaseModel):
    id: UUID
    list_id: UUID
    lead_id: UUID
    status: DraftStatus
    version: int
    language: Language
    instructions: str
    to_email: str | None
    subject: str
    body: str
    origin: str | None
    model: str | None
    error: str | None
    edited_by: str | None
    reviewed_by: str | None
    reviewed_at: datetime | None
    generated_at: datetime | None
    company_name: str
    lead_rank: int
    lead_score: int
    lead_status: str
    selection_reasons: list[str]
    facts_used: list[str]
    email_options: list[EmailOption]
    issues: list[IssueOut]
    footer: FooterOut


class DraftPage(BaseModel):
    items: list[DraftOut]
    total: int
    counts: dict[str, int]


class DraftVersion(BaseModel):
    version: int


class HtmlOut(BaseModel):
    html: str


class LogoOut(BaseModel):
    data_url: str | None = None
    width: int | None = None
    height: int | None = None


class SignatureFileOut(BaseModel):
    active: bool
    warnings: list[str] = []


Email = Annotated[
    str,
    Field(max_length=254, pattern=r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(\.[A-Za-z0-9\-]+)+$"),
]


class _MailboxBase(BaseModel):
    model_config = ConfigDict(from_attributes=True, str_strip_whitespace=True)

    email: Email
    from_name: str = Field(default="", max_length=120, pattern=r"^[^\r\n]*$")
    host: str = Field(max_length=253, pattern=r"^[A-Za-z0-9.\-]+$")
    port: int = Field(ge=1, le=65535)
    security: Literal["ssl", "starttls", "none"]
    username: str = Field(min_length=1, max_length=254)
    # Where replies are read (IMAP). None: they are not read.
    imap_host: str | None = Field(default=None, max_length=253, pattern=r"^[A-Za-z0-9.\-]+$")
    imap_port: int = Field(default=993, ge=1, le=65535)
    test_recipient: Email | None = None
    daily_limit: int = Field(default=40, ge=1, le=80)
    timezone: str = "Africa/Tunis"
    hour_start: int = Field(default=8, ge=0, le=23)
    hour_end: int = Field(default=18, ge=1, le=24)


class MailboxIn(_MailboxBase):
    password: str | None = Field(default=None, max_length=500)

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v: str) -> str:
        if v not in available_timezones():
            raise ValueError("unknown time zone")
        return v

    @model_validator(mode="after")
    def _hours(self) -> MailboxIn:
        if self.hour_start >= self.hour_end:
            raise PydanticCustomError("hours_order", "hour_start must be before hour_end")
        return self


class MailboxOut(_MailboxBase):
    paused: bool
    paused_reason: str | None
    verified_at: datetime | None
    synced_at: datetime | None
    sync_error: str | None


class SendingOut(BaseModel):
    mode: Literal["off", "test", "live"]
    live_blockers: list[str]
    mailbox: MailboxOut | None
    sent_today: int


class PauseIn(BaseModel):
    paused: bool


class ExclusionIn(BaseModel):
    value: str = Field(max_length=254)

    @field_validator("value")
    @classmethod
    def _value(cls, v: str) -> str:
        v = v.strip().lower().removeprefix("@")
        if not re.fullmatch(r"(?:[\w.%+-]+@)?[\w-]+(?:\.[\w-]+)+", v):
            raise ValueError("not an email address or a domain")
        return v


class ExclusionOut(_ORM):
    id: UUID
    value: str
    reason: Literal["unsubscribed", "manual", "reply"]
    created_at: datetime


class TestSendOut(BaseModel):
    to_email: str
    subject: str


class SendBatchOut(BaseModel):
    queued: int
    refused: int


class DevLoginIn(BaseModel):
    erp_tenant_id: str = Field(min_length=1, max_length=64)
    tenant_name: str = Field(min_length=1, max_length=120)
    email: str = Field(min_length=3, max_length=200)
    roles: list[Literal["admin", "manager", "sdr", "viewer"]] = ["manager"]


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    tenant_id: UUID


# ------------------------------------------------------------------------ replies
ReplyCategory = Literal[
    "interested", "not_now", "wrong_person", "refused", "unsubscribe", "absent", "bounce", "other"
]


class SuggestionOut(BaseModel):
    status: Literal["writing", "ready"]
    body: str = ""
    origin: Literal["ai", "template"] | None = None
    issues: list[IssueOut] = []


NextStep = Literal["answer", "follow_up", "opportunity", "hand_over", "stop"]


class DecisionOut(BaseModel):
    """The next step for a reply: proposed by the agent, then settled by a person."""

    # due: the follow-up date has come; done: the answer it asked for was sent
    status: Literal["thinking", "proposed", "approved", "dismissed", "failed", "due", "done"]
    action: NextStep | None = None
    by: Literal["agent", "person"] | None = None
    reason: str = ""
    date: dt.date | None = None
    owner: str | None = None  # hand_over: the salesperson


class NextStepIn(BaseModel):
    # An answer is approved by sending it.
    action: Literal["follow_up", "opportunity", "hand_over", "stop", "dismiss"]
    date: dt.date | None = None


class AnswerOut(BaseModel):
    body: str
    to_email: str
    sent_at: datetime
    sent_by: str
    uncertain: bool  # the connection was cut: it may have left


class AnswerIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    body: str = Field(min_length=1, max_length=8000)


class ReplyOut(BaseModel):
    id: UUID
    test: bool  # answers a test email: no effect on the company
    company_id: UUID | None
    company_name: str | None
    list_id: UUID | None
    from_email: str
    from_name: str
    subject: str
    body: str
    attachments: list[str]
    received_at: datetime
    category: ReplyCategory | None  # None: being sorted
    category_source: Literal["ai", "rules", "person"] | None
    bounce: Literal["hard", "soft", "blocked"] | None
    handled_at: datetime | None
    handled_by: str | None
    sent_to: str
    sent_subject: str
    sent_body: str | None
    sent_at: datetime | None
    suggestion: SuggestionOut | None  # an answer to read, change and send
    decision: DecisionOut | None
    follow_up_at: datetime | None  # planned: the reply comes back to the to-do list then
    answers: list[AnswerOut]
    answer_to: str | None  # where an answer would go
    answer_blocked: str | None  # why none can be sent now
    opportunity_id: UUID | None


class ReplyPage(BaseModel):
    items: list[ReplyOut]
    total: int
    counts: dict[str, int]
    todo: int
    planned: int  # follow-ups waiting for their date
    reading: bool
    mailbox: str | None
    synced_at: datetime | None
    sync_error: str | None
    ai: bool
    agent: bool


class ReplyPatch(BaseModel):
    category: ReplyCategory | None = None
    handled: bool | None = None


class ReplyCheckOut(BaseModel):
    new: int


# ------------------------------------------------------------------- opportunities
class ExchangeOut(BaseModel):
    direction: Literal["in", "out"]
    at: datetime
    address: str
    subject: str
    text: str
    category: ReplyCategory | None


class OpportunityOut(BaseModel):
    id: UUID
    test: bool
    company_name: str
    contact_name: str
    contact_email: str
    owner: str
    open: bool
    status: Literal["pending", "synced", "failed"]
    reference: str | None  # the opportunity's number in the ERP
    known_company: bool
    simulated: bool
    created_at: datetime


class OpportunityDetail(OpportunityOut):
    phones: list[str]
    website: str | None
    address: str | None
    history: list[ExchangeOut]


# ----------------------------------------------------------------------- campaigns
class CampaignStep(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    delay_days: int = Field(ge=2, le=60)  # at least 2 days between two emails (spec 4.6 bis)
    body: str = Field(min_length=1, max_length=4000)


class CampaignIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    list_id: UUID
    name: str = Field(min_length=1, max_length=120)
    kind: Literal["test", "real"]
    language: Language = "fr"
    steps: list[CampaignStep] = Field(min_length=1, max_length=5)


class CampaignOut(BaseModel):
    id: UUID
    list_id: UUID
    list_name: str
    name: str
    kind: Literal["test", "real"]
    status: Literal["active", "paused", "stopped", "finished"]
    language: Language
    steps: list[CampaignStep]
    counts: dict[str, int]
    created_at: datetime


class EnrollmentOut(BaseModel):
    id: UUID
    company_name: str
    status: Literal["active", "finished", "replied", "bounced", "unsubscribed", "stopped", "failed"]
    sent: int
    last_sent_at: datetime | None
    next_at: datetime | None
    error: str | None


class CampaignDetail(CampaignOut):
    enrollments: list[EnrollmentOut]


class CampaignStatusIn(BaseModel):
    status: Literal["active", "paused", "stopped"]


# ----------------------------------------------------------------------- dashboard
class DashboardFigures(BaseModel):
    sent: int  # first emails and follow-ups
    contacted: int  # companies those emails went to
    replied: int  # of these companies, how many answered
    meetings: int | None = None  # not tracked yet: never a made-up zero
    opportunities: int


class DashboardWeek(BaseModel):
    start: date
    number: int
    replies: int


class DashboardEvent(BaseModel):
    type: Literal["sent", "follow_up", "reply", "blocked", "paused", "to_validate", "unsubscribed"]
    at: datetime
    count: int
    company: str | None
    list_id: UUID | None
    list_name: str | None
    detail: str | None


class DashboardCampaign(BaseModel):
    id: UUID
    name: str
    test: bool
    status: Literal["active", "paused"]
    contacted: int
    replied: int
    meetings: int | None = None


class DashboardOut(BaseModel):
    days: int
    test: bool  # figures of test emails: nothing has left for a company yet
    current: DashboardFigures
    previous: DashboardFigures
    weeks: list[DashboardWeek]
    activity: list[DashboardEvent]
    campaigns: list[DashboardCampaign]
