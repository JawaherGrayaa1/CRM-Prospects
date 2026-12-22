from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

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


DraftStatus = Literal["pending", "draft", "approved", "rejected", "failed"]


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


class DevLoginIn(BaseModel):
    erp_tenant_id: str = Field(min_length=1, max_length=64)
    tenant_name: str = Field(min_length=1, max_length=120)
    email: str = Field(min_length=3, max_length=200)
    roles: list[Literal["admin", "manager", "sdr", "viewer"]] = ["manager"]


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    tenant_id: UUID
