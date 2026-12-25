"""An interested prospect becomes an opportunity in the ERP CRM, with its company, its contact
and everything that was said (EF-70, EF-71, EF-72).

One opportunity per company. Our row is written with the reply; a job then hands its current
state to the ERP, again after each new message, so a slow or absent ERP loses nothing. What
comes from TEST emails is shown here but never handed to the real ERP."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import tenant_session
from app.models import (
    AuditLog,
    Campaign,
    Company,
    ContactPoint,
    EmailReply,
    EmailSend,
    Enrollment,
    Opportunity,
)
from app.modules.erp.client import Exchange, HandOver, MockErpClient, get_erp_client
from app.modules.jobs import queue


def _audit(actor: str, action: str, o: Opportunity, **data) -> AuditLog:
    return AuditLog(
        actor=actor, action=action, entity="opportunity", entity_id=str(o.id), data=data
    )


async def owner_of(s: AsyncSession, send: EmailSend) -> str:
    """The salesperson behind the email: who launched the campaign, or who sent it."""
    q = (
        select(Campaign.created_by)
        .join(Enrollment, Enrollment.campaign_id == Campaign.id)
        .where(Enrollment.id == send.enrollment_id)
    )
    return (await s.execute(q)).scalar_one_or_none() or send.created_by


async def follow_reply(
    s: AsyncSession, reply: EmailReply, send: EmailSend, category: str, actor: str
) -> None:
    """Called each time the meaning of a reply is set or changed."""
    if send.company_id is None or category in ("absent", "bounce"):
        return
    q = select(Opportunity).where(
        Opportunity.company_id == send.company_id, Opportunity.kind == send.kind
    )
    o = (await s.execute(q.with_for_update())).scalar_one_or_none()
    if category == "interested":
        if o is None:
            stmt = (
                insert(Opportunity)
                .values(
                    company_id=send.company_id,
                    kind=send.kind,
                    reply_id=reply.id,
                    contact_name=reply.from_name,
                    contact_email=reply.from_email,
                    owner=await owner_of(s, send),
                )
                .on_conflict_do_nothing()
                .returning(Opportunity)
            )
            o = (await s.execute(stmt)).scalar_one_or_none()
            if o is None:  # two replies at the same moment: the other one created it
                o = (await s.execute(q.with_for_update())).scalar_one()
            else:
                s.add(_audit(actor, "opportunity.created", o, reply_id=str(reply.id)))
        elif not o.open:
            o.open = True
            o.reply_id = reply.id
            o.contact_name, o.contact_email = reply.from_name, reply.from_email
            s.add(_audit(actor, "opportunity.reopened", o, reply_id=str(reply.id)))
    elif o is not None and o.open and o.reply_id == reply.id:
        # The reply that opened it did not mean "interested" after all.
        o.open = False
        s.add(_audit(actor, "opportunity.closed", o, category=category))
    if o is not None:
        await hand_over_soon(s, o)


async def follow_answer(s: AsyncSession, send: EmailSend) -> None:
    """An answer was sent: the ERP must show it too."""
    q = select(Opportunity).where(
        Opportunity.company_id == send.company_id, Opportunity.kind == send.kind
    )
    if o := (await s.execute(q.with_for_update())).scalar_one_or_none():
        await hand_over_soon(s, o)


async def hand_over_soon(s: AsyncSession, o: Opportunity) -> None:
    o.status = "pending"
    await queue.enqueue(s, "push_opportunity", {"opportunity_id": str(o.id)}, max_attempts=5)


async def history(s: AsyncSession, company_id: UUID, kind: str) -> list[Exchange]:
    """Every email to and from this company, oldest first. The sender's clock may be wrong: a
    reply never shows before the email it answers."""
    mine = (EmailSend.company_id == company_id, EmailSend.kind == kind)
    q = select(EmailSend).where(*mine, EmailSend.status.in_(("sent", "unknown")))
    out = [
        Exchange(
            id=str(x.id), direction="out", at=x.attempted_at, address=x.to_email,
            subject=x.subject, text=x.body or "",
        )
        for x in (await s.execute(q)).scalars()
    ]  # fmt: skip
    q = select(EmailReply, EmailSend.attempted_at)
    q = q.join(EmailSend, EmailSend.id == EmailReply.send_id).where(*mine)
    out += [
        Exchange(
            id=str(r.id), direction="in", at=max(r.received_at, asked_at), address=r.from_email,
            subject=r.subject, text=r.body, category=r.category,
        )
        for r, asked_at in (await s.execute(q)).all()
        if r.bounce is None
    ]  # fmt: skip
    return sorted(out, key=lambda x: (x.at, x.direction == "in"))


async def push(tenant_id: UUID, opportunity_id: UUID) -> dict:
    """The push_opportunity job. Sends the whole current state, so running it twice, late or
    out of order gives the same result."""
    async with tenant_session(tenant_id) as s:
        q = select(Opportunity, Company).join(Company, Company.id == Opportunity.company_id)
        row = (await s.execute(q.where(Opportunity.id == opportunity_id))).first()
        if row is None:
            return {"skipped": "gone"}
        o, company = row
        q = select(ContactPoint.value).where(
            ContactPoint.company_id == company.id, ContactPoint.kind == "phone"
        )
        given = HandOver(
            id=o.id,
            company_name=company.name,
            website=company.domain,
            address=company.address or company.locality,
            phones=list((await s.execute(q.order_by(ContactPoint.confidence.desc()))).scalars()),
            contact_name=o.contact_name,
            contact_email=o.contact_email,
            owner=o.owner,
            open=o.open,
            history=await history(s, company.id, o.kind),
        )
    erp = get_erp_client() if o.kind == "real" else MockErpClient()
    refs = await erp.save_opportunity(tenant_id, given)
    async with tenant_session(tenant_id) as s:
        q = select(Opportunity).where(Opportunity.id == opportunity_id).with_for_update()
        o = (await s.execute(q)).scalar_one_or_none()
        if o is not None:
            o.erp, o.synced_at = refs, datetime.now(UTC)
            # Something newer may be waiting its turn: it will say "synced" itself.
            if o.open == given.open and len(given.history) == len(
                await history(s, o.company_id, o.kind)
            ):
                o.status = "synced"
            s.add(_audit("system", "opportunity.handed_over", o, messages=len(given.history)))
    return {"handed_over": True}


async def push_failed(tenant_id: UUID, opportunity_id: UUID) -> None:
    async with tenant_session(tenant_id) as s:
        await s.execute(
            update(Opportunity).where(Opportunity.id == opportunity_id).values(status="failed")
        )
