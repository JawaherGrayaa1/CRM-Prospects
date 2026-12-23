import csv
import io
from collections import defaultdict
from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select, update

from app.api.deps import TenantDB
from app.api.schemas import (
    BulkStatus,
    CompanyOut,
    ContactOut,
    JobOut,
    LeadListIn,
    LeadListOut,
    LeadOut,
    LeadPage,
    LeadPatch,
    LeadStatus,
    WebsiteCounts,
)
from app.core.security import CurrentPrincipal, Writer
from app.models import AuditLog, Company, ContactPoint, Icp, Job, Lead, LeadList
from app.modules.jobs import queue
from app.modules.leads.contacts import best_first
from app.modules.places.geo import GOVERNORATES

router = APIRouter(tags=["lead-lists"])

_ICP_FIELDS = (
    "name",
    "description",
    "sectors",
    "categories",
    "governorates",
    "localities",
    "keywords",
    "exclude_keywords",
    "sources",
    "require_contact",
    "min_score",
    "weights",
)


async def _get_list(db, list_id: UUID) -> LeadList:
    ll = (await db.execute(select(LeadList).where(LeadList.id == list_id))).scalar_one_or_none()
    if ll is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Lead list not found")
    return ll


async def _list_out(db, ll: LeadList) -> LeadListOut:
    job = (
        await db.execute(select(Job).where(Job.idempotency_key == f"lead_list:{ll.id}"))
    ).scalar_one_or_none()
    counts = dict(
        (
            await db.execute(
                select(Lead.status, func.count()).where(Lead.list_id == ll.id).group_by(Lead.status)
            )
        ).all()
    )
    out = LeadListOut.model_validate(ll)
    out.job = JobOut.model_validate(job) if job else None
    out.counts = counts
    return out


async def _website_counts(db, ll: LeadList) -> WebsiteCounts:
    """Sites are read by the web search, then by the enrichment stage for companies that
    still have no email. Computed here from the stats of both, so that lists built before
    this existed are right too. A site the web search could not open and enrichment tried
    again counts as two. Sites already read for an earlier list count as read."""
    web = ll.stats.get("web_search") or {}
    dropped = web.get("dropped") or {}
    found = web.get("sites", 0)
    unread = dropped.get("unreadable", 0) + dropped.get("blocked_by_robots", 0)
    # From the saved contacts, not the stats: a site read for an earlier list is not read
    # again, but its emails are in this list all the same.
    emails = await db.execute(
        select(func.count())
        .select_from(ContactPoint)
        .where(
            ContactPoint.company_id.in_(select(Lead.company_id).where(Lead.list_id == ll.id)),
            ContactPoint.kind == "email",
            ContactPoint.provenance.contains([{"source": "website"}]),
        )
    )
    return WebsiteCounts(
        found=found + ll.stats.get("websites_to_read", 0),
        read=found - unread + ll.stats.get("websites_read_ok", 0),
        emails=emails.scalar_one(),
    )


@router.post("/lead-lists", response_model=LeadListOut, status_code=status.HTTP_202_ACCEPTED)
async def create_list(body: LeadListIn, db: TenantDB, p: Writer):
    """Starts a search for the ICP. The list is built asynchronously by a worker; poll
    GET /lead-lists/{id} for progress."""
    icp = (await db.execute(select(Icp).where(Icp.id == body.icp_id))).scalar_one_or_none()
    if icp is None or icp.archived:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "ICP not found")
    snapshot = {f: getattr(icp, f) for f in _ICP_FIELDS}  # results stay explainable later
    name = body.name or f"{icp.name} – {datetime.now(UTC):%Y-%m-%d %H:%M}"
    ll = LeadList(
        icp_id=icp.id,
        name=name,
        icp_snapshot=snapshot,
        max_leads=body.max_leads,
        created_by=p.user_id,
    )
    db.add(ll)
    await db.flush()
    # Same transaction as the list: a list never exists without its job, and vice versa.
    await queue.enqueue(
        db, "build_lead_list", {"list_id": str(ll.id)}, idempotency_key=f"lead_list:{ll.id}"
    )
    db.add(
        AuditLog(
            actor=p.user_id,
            action="lead_list.created",
            entity="lead_list",
            entity_id=str(ll.id),
            data={"icp_id": str(icp.id)},
        )
    )
    await db.flush()
    await db.refresh(ll)
    return await _list_out(db, ll)


@router.get("/lead-lists", response_model=list[LeadListOut])
async def list_lists(
    db: TenantDB, _: CurrentPrincipal, icp_id: UUID | None = None, limit: int = Query(50, le=200)
):
    q = select(LeadList).order_by(LeadList.created_at.desc()).limit(limit)
    if icp_id:
        q = q.where(LeadList.icp_id == icp_id)
    return [await _list_out(db, ll) for ll in (await db.execute(q)).scalars()]


@router.get("/lead-lists/{list_id}", response_model=LeadListOut)
async def get_list(list_id: UUID, db: TenantDB, _: CurrentPrincipal):
    ll = await _get_list(db, list_id)
    out = await _list_out(db, ll)
    out.websites = await _website_counts(db, ll)
    return out


@router.post("/lead-lists/{list_id}/cancel", response_model=LeadListOut)
async def cancel_list(list_id: UUID, db: TenantDB, p: Writer):
    ll = await _get_list(db, list_id)
    if ll.status in ("queued", "running"):
        ll.status = "cancelled"
        await db.execute(
            update(Job)
            .where(Job.idempotency_key == f"lead_list:{ll.id}", Job.status == "queued")
            .values(status="cancelled")
        )
        db.add(
            AuditLog(
                actor=p.user_id,
                action="lead_list.cancelled",
                entity="lead_list",
                entity_id=str(ll.id),
            )
        )
    await db.flush()
    return await _list_out(db, ll)


def _leads_query(list_id: UUID, status_: LeadStatus | None, min_score: int | None, q: str | None):
    stmt = (
        select(Lead, Company)
        .join(Company, Company.id == Lead.company_id)
        .where(Lead.list_id == list_id)
    )
    if status_:
        stmt = stmt.where(Lead.status == status_)
    if min_score is not None:
        stmt = stmt.where(Lead.score >= min_score)
    if q:
        stmt = stmt.where(Company.name.ilike(f"%{q.strip()}%"))
    return stmt


async def _contacts_for(db, company_ids: list[UUID]) -> dict[UUID, list[ContactPoint]]:
    out: dict[UUID, list[ContactPoint]] = defaultdict(list)
    if company_ids:
        rows = await db.execute(
            select(ContactPoint)
            .where(ContactPoint.company_id.in_(company_ids))
            .order_by(ContactPoint.kind, ContactPoint.confidence.desc())
        )
        for cp in rows.scalars():
            out[cp.company_id].append(cp)
    return out


def _lead_out(lead: Lead, company: Company, contacts: list[ContactPoint]) -> LeadOut:
    fields = {f: getattr(lead, f) for f in LeadOut.model_fields if f not in ("company", "contacts")}
    return LeadOut(
        **fields,
        company=CompanyOut.model_validate(company),
        contacts=[ContactOut.model_validate(c) for c in contacts],
    )


@router.get("/lead-lists/{list_id}/leads", response_model=LeadPage)
async def list_leads(
    list_id: UUID,
    db: TenantDB,
    _: CurrentPrincipal,
    status_: LeadStatus | None = Query(None, alias="status"),
    min_score: int | None = Query(None, ge=0, le=100),
    q: str | None = None,
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
):
    await _get_list(db, list_id)
    base = _leads_query(list_id, status_, min_score, q)
    total = (await db.execute(select(func.count()).select_from(base.subquery()))).scalar_one()
    rows = (await db.execute(base.order_by(Lead.rank).limit(limit).offset(offset))).all()
    contacts = await _contacts_for(db, [c.id for _, c in rows])
    return LeadPage(
        items=[_lead_out(lead, c, contacts[c.id]) for lead, c in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/leads/{lead_id}", response_model=LeadOut)
async def get_lead(lead_id: UUID, db: TenantDB, _: CurrentPrincipal):
    row = (
        await db.execute(
            select(Lead, Company)
            .join(Company, Company.id == Lead.company_id)
            .where(Lead.id == lead_id)
        )
    ).first()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Lead not found")
    lead, company = row
    return _lead_out(lead, company, (await _contacts_for(db, [company.id]))[company.id])


@router.patch("/leads/{lead_id}", response_model=LeadOut)
async def patch_lead(lead_id: UUID, body: LeadPatch, db: TenantDB, p: Writer):
    lead = (await db.execute(select(Lead).where(Lead.id == lead_id))).scalar_one_or_none()
    if lead is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Lead not found")
    if body.status:
        lead.status = body.status
        lead.reviewed_by = p.user_id
        lead.reviewed_at = datetime.now(UTC)
    if body.note is not None:
        lead.note = body.note
    db.add(
        AuditLog(
            actor=p.user_id,
            action="lead.updated",
            entity="lead",
            entity_id=str(lead.id),
            data=body.model_dump(exclude_none=True),
        )
    )
    await db.flush()
    return await get_lead(lead_id, db, p)


@router.post("/lead-lists/{list_id}/leads/bulk-status")
async def bulk_status(list_id: UUID, body: BulkStatus, db: TenantDB, p: Writer) -> dict:
    """Validate/reject many leads at once, e.g. everything scoring >= 70 (EF-AGT-09)."""
    await _get_list(db, list_id)
    if body.lead_ids is None and body.min_score is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Provide lead_ids or min_score")
    stmt = update(Lead).where(Lead.list_id == list_id)
    if body.lead_ids is not None:
        stmt = stmt.where(Lead.id.in_(body.lead_ids))
    if body.min_score is not None:
        stmt = stmt.where(Lead.score >= body.min_score)
    if body.only_status:
        stmt = stmt.where(Lead.status == body.only_status)
    res = await db.execute(
        stmt.values(status=body.status, reviewed_by=p.user_id, reviewed_at=datetime.now(UTC))
    )
    db.add(
        AuditLog(
            actor=p.user_id,
            action="leads.bulk_status",
            entity="lead_list",
            entity_id=str(list_id),
            data=body.model_dump(mode="json"),
        )
    )
    return {"updated": res.rowcount}


def _safe(v) -> str:
    """Neutralise spreadsheet formula injection in exported cells."""
    s = "" if v is None else str(v)
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s


@router.get("/lead-lists/{list_id}/export.csv")
async def export_csv(
    list_id: UUID,
    db: TenantDB,
    _: CurrentPrincipal,
    status_: LeadStatus | None = Query(None, alias="status"),
):
    ll = await _get_list(db, list_id)
    rows = (await db.execute(_leads_query(list_id, status_, None, None).order_by(Lead.rank))).all()
    contacts = await _contacts_for(db, [c.id for _, c in rows])
    buf = io.StringIO()
    buf.write("﻿")  # Excel-friendly UTF-8 (Arabic names)
    w = csv.writer(buf)
    w.writerow(
        [
            "rank",
            "score",
            "rule_score",
            "ai_score",
            "status",
            "company",
            "category",
            "sectors",
            "governorate",
            "locality",
            "address",
            "website",
            "best_email",
            "emails",
            "best_phone",
            "phones",
            "ai_reason",
            "reasons",
            "sources",
        ]
    )
    for lead, c in rows:
        cps = contacts[c.id]
        emails = best_first([x for x in cps if x.kind == "email" and x.verification != "invalid"])
        phones = best_first([x for x in cps if x.kind == "phone"])
        site = next((x.value for x in cps if x.kind == "website"), c.domain)
        w.writerow(
            [
                _safe(x)
                for x in [
                    lead.rank,
                    lead.score,
                    lead.rule_score,
                    lead.ai_score,
                    lead.status,
                    c.name,
                    c.category,
                    " ".join(c.sectors or []),
                    GOVERNORATES.get(c.governorate_code or "", ("",))[0],
                    c.locality,
                    c.address,
                    site,
                    emails[0].value if emails else "",
                    " ".join(e.value for e in emails),
                    phones[0].value if phones else "",
                    " ".join(x.value for x in phones),
                    lead.ai_reason,
                    "; ".join(lead.breakdown.get("reasons", [])),
                    " ".join(sorted({r.get("source", "") for r in c.source_refs or []})),
                ]
            ]
        )
    filename = f"leads-{ll.id}.csv"
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
