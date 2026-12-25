"""ORM mappings. The schema itself is owned by Alembic migrations (RLS, functions and
grants are SQL), so these classes only describe columns the application reads/writes.
Server defaults (ids, tenant_id = current_tenant(), timestamps) are filled by Postgres."""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    Integer,
    LargeBinary,
    SmallInteger,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func, text

from app.core.db import Base

_uuid_pk = dict(primary_key=True, server_default=text("gen_random_uuid()"))
_tenant = dict(server_default=text("current_tenant()"))
TextArray = ARRAY(Text)


class Tenant(Base):
    __tablename__ = "tenants"
    id: Mapped[UUID] = mapped_column(PGUUID, **_uuid_pk)
    erp_tenant_id: Mapped[str | None] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    plan: Mapped[str] = mapped_column(Text, server_default="trial")
    status: Mapped[str] = mapped_column(Text, server_default="active")
    settings: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))


class Place(Base):
    __tablename__ = "places"
    id: Mapped[UUID] = mapped_column(PGUUID, **_uuid_pk)
    source: Mapped[str] = mapped_column(Text)
    source_id: Mapped[str] = mapped_column(Text)
    source_release: Mapped[str | None] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    name_norm: Mapped[str] = mapped_column(Text)
    category: Mapped[str | None] = mapped_column(Text)
    category_path: Mapped[list[str]] = mapped_column(TextArray)
    sectors: Mapped[list[str]] = mapped_column(TextArray)
    lat: Mapped[float] = mapped_column(Float)
    lon: Mapped[float] = mapped_column(Float)
    governorate_code: Mapped[str | None] = mapped_column(Text)
    delegation: Mapped[str | None] = mapped_column(Text)
    locality: Mapped[str | None] = mapped_column(Text)
    address: Mapped[str | None] = mapped_column(Text)
    postcode: Mapped[str | None] = mapped_column(Text)
    websites: Mapped[list[str]] = mapped_column(TextArray)
    domain: Mapped[str | None] = mapped_column(Text)
    phones: Mapped[list[str]] = mapped_column(TextArray)
    emails: Mapped[list[str]] = mapped_column(TextArray)
    socials: Mapped[list[str]] = mapped_column(TextArray)
    source_confidence: Mapped[float | None] = mapped_column(Float)
    operating_status: Mapped[str | None] = mapped_column(Text)
    loaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Icp(Base):
    __tablename__ = "icps"
    id: Mapped[UUID] = mapped_column(PGUUID, **_uuid_pk)
    tenant_id: Mapped[UUID] = mapped_column(PGUUID, **_tenant)
    name: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text, default="")
    sectors: Mapped[list[str]] = mapped_column(TextArray, default=list)
    categories: Mapped[list[str]] = mapped_column(TextArray, default=list)
    governorates: Mapped[list[str]] = mapped_column(TextArray, default=list)
    localities: Mapped[list[str]] = mapped_column(TextArray, default=list)
    keywords: Mapped[list[str]] = mapped_column(TextArray, default=list)
    exclude_keywords: Mapped[list[str]] = mapped_column(TextArray, default=list)
    sources: Mapped[list[str]] = mapped_column(TextArray, default=lambda: ["overture", "osm"])
    require_contact: Mapped[bool] = mapped_column(Boolean, default=False)
    min_score: Mapped[int] = mapped_column(SmallInteger, default=0)
    weights: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    created_by: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Company(Base):
    __tablename__ = "companies"
    id: Mapped[UUID] = mapped_column(PGUUID, **_uuid_pk)
    tenant_id: Mapped[UUID] = mapped_column(PGUUID, **_tenant)
    dedupe_key: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    name_norm: Mapped[str] = mapped_column(Text)
    domain: Mapped[str | None] = mapped_column(Text)
    category: Mapped[str | None] = mapped_column(Text)
    sectors: Mapped[list[str]] = mapped_column(TextArray, default=list)
    governorate_code: Mapped[str | None] = mapped_column(Text)
    locality: Mapped[str | None] = mapped_column(Text)
    address: Mapped[str | None] = mapped_column(Text)
    lat: Mapped[float | None] = mapped_column(Float)
    lon: Mapped[float | None] = mapped_column(Float)
    source_refs: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    website_summary: Mapped[str | None] = mapped_column(Text)
    enriched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ContactPoint(Base):
    __tablename__ = "contact_points"
    id: Mapped[UUID] = mapped_column(PGUUID, **_uuid_pk)
    tenant_id: Mapped[UUID] = mapped_column(PGUUID, **_tenant)
    company_id: Mapped[UUID] = mapped_column(PGUUID)
    kind: Mapped[str] = mapped_column(Text)
    value: Mapped[str] = mapped_column(Text)
    label: Mapped[str | None] = mapped_column(Text)
    provenance: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    confidence: Mapped[int] = mapped_column(SmallInteger, default=0)
    verification: Mapped[str] = mapped_column(Text, default="unverified")
    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class LeadList(Base):
    __tablename__ = "lead_lists"
    id: Mapped[UUID] = mapped_column(PGUUID, **_uuid_pk)
    tenant_id: Mapped[UUID] = mapped_column(PGUUID, **_tenant)
    icp_id: Mapped[UUID] = mapped_column(PGUUID)
    name: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, default="queued")
    icp_snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB)
    max_leads: Mapped[int] = mapped_column(Integer, default=200)
    stats: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    error: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Lead(Base):
    __tablename__ = "leads"
    id: Mapped[UUID] = mapped_column(PGUUID, **_uuid_pk)
    tenant_id: Mapped[UUID] = mapped_column(PGUUID, **_tenant)
    list_id: Mapped[UUID] = mapped_column(PGUUID)
    company_id: Mapped[UUID] = mapped_column(PGUUID)
    rank: Mapped[int] = mapped_column(Integer)
    score: Mapped[int] = mapped_column(SmallInteger)
    rule_score: Mapped[int] = mapped_column(SmallInteger)
    ai_score: Mapped[int | None] = mapped_column(SmallInteger)
    breakdown: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    ai_reason: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, default="to_validate")
    reviewed_by: Mapped[str | None] = mapped_column(Text)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EmailDraft(Base):
    __tablename__ = "email_drafts"
    id: Mapped[UUID] = mapped_column(PGUUID, **_uuid_pk)
    tenant_id: Mapped[UUID] = mapped_column(PGUUID, **_tenant)
    list_id: Mapped[UUID] = mapped_column(PGUUID)
    lead_id: Mapped[UUID] = mapped_column(PGUUID)
    company_id: Mapped[UUID] = mapped_column(PGUUID)
    status: Mapped[str] = mapped_column(Text, default="pending")
    version: Mapped[int] = mapped_column(Integer, default=1)
    language: Mapped[str] = mapped_column(Text)
    instructions: Mapped[str] = mapped_column(Text, default="")
    to_email: Mapped[str | None] = mapped_column(Text)
    subject: Mapped[str] = mapped_column(Text, default="")
    body: Mapped[str] = mapped_column(Text, default="")
    origin: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str | None] = mapped_column(Text)
    prompt_version: Mapped[str | None] = mapped_column(Text)
    context: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    error: Mapped[str | None] = mapped_column(Text)
    edited_by: Mapped[str | None] = mapped_column(Text)
    edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reviewed_by: Mapped[str | None] = mapped_column(Text)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    generated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SenderLogo(Base):
    __tablename__ = "sender_logos"
    tenant_id: Mapped[UUID] = mapped_column(PGUUID, primary_key=True, **_tenant)
    png: Mapped[bytes] = mapped_column(LargeBinary)
    width: Mapped[int] = mapped_column(Integer)
    height: Mapped[int] = mapped_column(Integer)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class HtmlSignatureRow(Base):
    __tablename__ = "html_signatures"
    tenant_id: Mapped[UUID] = mapped_column(PGUUID, primary_key=True, **_tenant)
    html: Mapped[str] = mapped_column(Text)
    plain: Mapped[str] = mapped_column(Text)
    images: Mapped[list[bytes]] = mapped_column(ARRAY(LargeBinary), default=list)
    warnings: Mapped[list[str]] = mapped_column(TextArray, default=list)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Mailbox(Base):
    __tablename__ = "mailboxes"
    tenant_id: Mapped[UUID] = mapped_column(PGUUID, primary_key=True, **_tenant)
    email: Mapped[str] = mapped_column(Text)
    from_name: Mapped[str] = mapped_column(Text, default="")
    host: Mapped[str] = mapped_column(Text)
    port: Mapped[int] = mapped_column(Integer)
    security: Mapped[str] = mapped_column(Text)
    username: Mapped[str] = mapped_column(Text)
    password_enc: Mapped[str] = mapped_column(Text)
    test_recipient: Mapped[str | None] = mapped_column(Text)
    daily_limit: Mapped[int] = mapped_column(Integer, default=40)
    timezone: Mapped[str] = mapped_column(Text, default="Africa/Tunis")
    hour_start: Mapped[int] = mapped_column(SmallInteger, default=8)
    hour_end: Mapped[int] = mapped_column(SmallInteger, default=18)
    paused: Mapped[bool] = mapped_column(Boolean, default=False)
    paused_reason: Mapped[str | None] = mapped_column(Text)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    imap_host: Mapped[str | None] = mapped_column(Text)
    imap_port: Mapped[int] = mapped_column(Integer, default=993)
    sync_uid: Mapped[int | None] = mapped_column(BigInteger)
    sync_uidvalidity: Mapped[int | None] = mapped_column(BigInteger)
    synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sync_error: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EmailExclusion(Base):
    __tablename__ = "email_exclusions"
    id: Mapped[UUID] = mapped_column(PGUUID, **_uuid_pk)
    tenant_id: Mapped[UUID] = mapped_column(PGUUID, **_tenant)
    value: Mapped[str] = mapped_column(Text)
    reason: Mapped[str] = mapped_column(Text)
    created_by: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EmailSend(Base):
    __tablename__ = "email_sends"
    id: Mapped[UUID] = mapped_column(PGUUID, **_uuid_pk)
    tenant_id: Mapped[UUID] = mapped_column(PGUUID, **_tenant)
    kind: Mapped[str] = mapped_column(Text)
    draft_id: Mapped[UUID | None] = mapped_column(PGUUID)
    draft_version: Mapped[int] = mapped_column(Integer)
    company_id: Mapped[UUID | None] = mapped_column(PGUUID)
    status: Mapped[str] = mapped_column(Text, default="queued")
    from_email: Mapped[str | None] = mapped_column(Text)
    to_email: Mapped[str] = mapped_column(Text)
    language: Mapped[str] = mapped_column(Text)
    enrollment_id: Mapped[UUID | None] = mapped_column(PGUUID)
    step: Mapped[int | None] = mapped_column(Integer, default=0)  # None: answer to a reply
    reply_id: Mapped[UUID | None] = mapped_column(PGUUID)
    subject: Mapped[str] = mapped_column(Text)
    body: Mapped[str | None] = mapped_column(Text)
    message_id: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    attempted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Campaign(Base):
    __tablename__ = "campaigns"
    id: Mapped[UUID] = mapped_column(PGUUID, **_uuid_pk)
    tenant_id: Mapped[UUID] = mapped_column(PGUUID, **_tenant)
    list_id: Mapped[UUID] = mapped_column(PGUUID)
    name: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, default="active")
    language: Mapped[str] = mapped_column(Text)
    steps: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    created_by: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Enrollment(Base):
    __tablename__ = "campaign_enrollments"
    id: Mapped[UUID] = mapped_column(PGUUID, **_uuid_pk)
    tenant_id: Mapped[UUID] = mapped_column(PGUUID, **_tenant)
    campaign_id: Mapped[UUID] = mapped_column(PGUUID)
    draft_id: Mapped[UUID] = mapped_column(PGUUID)
    kind: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, default="active")
    next_step: Mapped[int] = mapped_column(Integer, default=0)
    next_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(Text)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EmailReply(Base):
    __tablename__ = "email_replies"
    id: Mapped[UUID] = mapped_column(PGUUID, **_uuid_pk)
    tenant_id: Mapped[UUID] = mapped_column(PGUUID, **_tenant)
    send_id: Mapped[UUID] = mapped_column(PGUUID)
    message_id: Mapped[str] = mapped_column(Text)
    from_email: Mapped[str] = mapped_column(Text)
    from_name: Mapped[str] = mapped_column(Text, default="")
    subject: Mapped[str] = mapped_column(Text, default="")
    body: Mapped[str] = mapped_column(Text, default="")
    attachments: Mapped[list[str]] = mapped_column(TextArray, default=list)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    category: Mapped[str | None] = mapped_column(Text)
    category_source: Mapped[str | None] = mapped_column(Text)
    bounce: Mapped[str | None] = mapped_column(Text)
    suggestion: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    decision: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    follow_up_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    handled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    handled_by: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Opportunity(Base):
    __tablename__ = "opportunities"
    id: Mapped[UUID] = mapped_column(PGUUID, **_uuid_pk)
    tenant_id: Mapped[UUID] = mapped_column(PGUUID, **_tenant)
    company_id: Mapped[UUID] = mapped_column(PGUUID)
    kind: Mapped[str] = mapped_column(Text)
    reply_id: Mapped[UUID | None] = mapped_column(PGUUID)
    contact_name: Mapped[str] = mapped_column(Text, default="")
    contact_email: Mapped[str] = mapped_column(Text)
    owner: Mapped[str] = mapped_column(Text)
    open: Mapped[bool] = mapped_column(Boolean, default=True)
    status: Mapped[str] = mapped_column(Text, default="pending")
    erp: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Job(Base):
    __tablename__ = "jobs"
    id: Mapped[UUID] = mapped_column(PGUUID, **_uuid_pk)
    tenant_id: Mapped[UUID] = mapped_column(PGUUID, **_tenant)
    kind: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    idempotency_key: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, default="queued")
    priority: Mapped[int] = mapped_column(SmallInteger, default=100)
    attempts: Mapped[int] = mapped_column(SmallInteger, default=0)
    max_attempts: Mapped[int] = mapped_column(SmallInteger, default=3)
    run_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    locked_by: Mapped[str | None] = mapped_column(Text)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    progress: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class UsageEvent(Base):
    __tablename__ = "usage_events"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(PGUUID, **_tenant)
    action: Mapped[str] = mapped_column(String)
    quantity: Mapped[int] = mapped_column(Integer, default=1)
    credits: Mapped[int] = mapped_column(Integer, default=0)
    ref: Mapped[str | None] = mapped_column(Text)
    meta: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


class DomainEvent(Base):
    __tablename__ = "domain_events"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(PGUUID, **_tenant)
    type: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(PGUUID, **_tenant)
    actor: Mapped[str] = mapped_column(Text)
    action: Mapped[str] = mapped_column(Text)
    entity: Mapped[str] = mapped_column(Text)
    entity_id: Mapped[str | None] = mapped_column(Text)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
