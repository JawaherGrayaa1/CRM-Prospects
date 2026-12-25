from uuid import UUID

from fastapi import APIRouter, HTTPException, Response, status
from sqlalchemy import select

from app.api.deps import TenantDB
from app.api.schemas import IcpIn, IcpOut, IcpPreview
from app.core.security import CurrentPrincipal, Writer
from app.models import AuditLog, Icp
from app.modules.leads.pipeline import query_from_icp
from app.modules.sourcing.registry import LIVE_SOURCES, get_connector

router = APIRouter(prefix="/icps", tags=["icps"])


async def _get(db, icp_id: UUID) -> Icp:
    icp = (await db.execute(select(Icp).where(Icp.id == icp_id))).scalar_one_or_none()
    if icp is None:  # RLS: another tenant's ICP is indistinguishable from a missing one
        raise HTTPException(status.HTTP_404_NOT_FOUND, "ICP not found")
    return icp


@router.get("", response_model=list[IcpOut])
async def list_icps(db: TenantDB, _: CurrentPrincipal, include_archived: bool = False):
    q = select(Icp).order_by(Icp.created_at.desc())
    if not include_archived:
        q = q.where(Icp.archived.is_(False))
    return (await db.execute(q)).scalars().all()


@router.post("", response_model=IcpOut, status_code=status.HTTP_201_CREATED)
async def create_icp(body: IcpIn, db: TenantDB, p: Writer):
    icp = Icp(**body.model_dump(), created_by=p.user_id)
    db.add(icp)
    await db.flush()
    db.add(AuditLog(actor=p.user_id, action="icp.created", entity="icp", entity_id=str(icp.id)))
    await db.refresh(icp)
    return icp


@router.get("/{icp_id}", response_model=IcpOut)
async def get_icp(icp_id: UUID, db: TenantDB, _: CurrentPrincipal):
    return await _get(db, icp_id)


@router.put("/{icp_id}", response_model=IcpOut)
async def update_icp(icp_id: UUID, body: IcpIn, db: TenantDB, p: Writer):
    icp = await _get(db, icp_id)
    for k, v in body.model_dump().items():
        setattr(icp, k, v)
    db.add(AuditLog(actor=p.user_id, action="icp.updated", entity="icp", entity_id=str(icp.id)))
    await db.flush()
    await db.refresh(icp)
    return icp


@router.delete("/{icp_id}", status_code=status.HTTP_204_NO_CONTENT)
async def archive_icp(icp_id: UUID, db: TenantDB, p: Writer):
    icp = await _get(db, icp_id)
    icp.archived = True
    db.add(AuditLog(actor=p.user_id, action="icp.archived", entity="icp", entity_id=str(icp.id)))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/preview", response_model=IcpPreview)
async def preview(body: IcpIn, db: TenantDB, _: CurrentPrincipal):
    """How many raw candidates each source has for these criteria (before dedupe).
    The web and the ERP are left out: they are read when the search runs."""
    q = query_from_icp(body.model_dump())
    counts = {
        src: await get_connector(src).count(db, q)
        for src in body.sources
        if src not in LIVE_SOURCES
    }
    return IcpPreview(candidates_by_source=counts, total_candidates=sum(counts.values()))
