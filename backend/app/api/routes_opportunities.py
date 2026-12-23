"""Interested prospects, as handed to the ERP CRM (EF-70 to EF-72)."""

from dataclasses import asdict
from uuid import UUID

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select

from app.api.deps import TenantDB
from app.api.schemas import ExchangeOut, OpportunityDetail, OpportunityOut
from app.core.security import CurrentPrincipal, Writer
from app.models import Company, ContactPoint, Opportunity
from app.modules.crm import service
from app.modules.erp.client import get_erp_client

router = APIRouter(prefix="/opportunities", tags=["opportunities"])


def _out(o: Opportunity, company: Company) -> dict:
    erp, test = o.erp or {}, o.kind == "test"
    fields = ("id", "contact_name", "contact_email", "owner", "open", "status", "created_at")
    return {
        **{f: getattr(o, f) for f in fields},
        "test": test,
        "company_name": company.name,
        "reference": erp.get("opportunity"),
        "known_company": bool(erp.get("known_company")),
        "simulated": test or get_erp_client().simulated,
    }


async def _row(db, opportunity_id: UUID, *, lock: bool = False):
    q = (
        select(Opportunity, Company)
        .join(Company, Company.id == Opportunity.company_id)
        .where(Opportunity.id == opportunity_id)
    )
    row = (await db.execute(q.with_for_update(of=Opportunity) if lock else q)).first()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Opportunity not found")
    return row


@router.get("", response_model=list[OpportunityOut])
async def list_opportunities(db: TenantDB, _: CurrentPrincipal):
    q = (
        select(Opportunity, Company)
        .join(Company, Company.id == Opportunity.company_id)
        .order_by(Opportunity.open.desc(), Opportunity.created_at.desc())
        .limit(500)
    )
    return [_out(o, c) for o, c in (await db.execute(q)).all()]


async def _detail(db, o: Opportunity, company: Company) -> OpportunityDetail:
    q = select(ContactPoint.value).where(
        ContactPoint.company_id == company.id, ContactPoint.kind == "phone"
    )
    return OpportunityDetail(
        **_out(o, company),
        phones=list((await db.execute(q.order_by(ContactPoint.confidence.desc()))).scalars()),
        website=company.domain,
        address=company.address or company.locality,
        history=[
            ExchangeOut(**{k: v for k, v in asdict(x).items() if k != "id"})
            for x in await service.history(db, company.id, o.kind)
        ],
    )


@router.get("/{opportunity_id}", response_model=OpportunityDetail)
async def get_opportunity(opportunity_id: UUID, db: TenantDB, _: CurrentPrincipal):
    return await _detail(db, *await _row(db, opportunity_id))


@router.post("/{opportunity_id}/retry", response_model=OpportunityDetail)
async def retry(opportunity_id: UUID, db: TenantDB, _: Writer):
    """Hands the opportunity over again after the ERP failed to answer."""
    o, company = await _row(db, opportunity_id, lock=True)
    if o.status == "failed":
        await service.hand_over_soon(db, o)
        await db.flush()
    return await _detail(db, o, company)
