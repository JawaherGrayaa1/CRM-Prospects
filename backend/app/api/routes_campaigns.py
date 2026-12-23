"""Campaigns: launch, follow, pause and stop (EF-12, EF-13, EF-40, EF-46, EF-58)."""

from uuid import UUID

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import func, or_, select

from app.api.deps import TenantDB
from app.api.routes_sending import _conflict, _not_ready, _require_live
from app.api.schemas import (
    CampaignDetail,
    CampaignIn,
    CampaignOut,
    CampaignStatusIn,
    EnrollmentOut,
)
from app.core.security import CurrentPrincipal, Writer
from app.models import Campaign, Company, EmailDraft, EmailSend, Enrollment, Lead, LeadList
from app.modules.campaigns import service
from app.modules.drafting.profile import load_profile
from app.modules.sending import service as sending

router = APIRouter(prefix="/campaigns", tags=["campaigns"])


async def _campaigns(db, *where) -> list[CampaignOut]:
    q = select(Campaign, LeadList.name).join(LeadList, LeadList.id == Campaign.list_id)
    rows = (await db.execute(q.where(*where).order_by(Campaign.created_at.desc()))).all()
    counts: dict[UUID, dict[str, int]] = {}
    q = (
        select(Enrollment.campaign_id, Enrollment.status, func.count())
        .where(Enrollment.campaign_id.in_([c.id for c, _ in rows]))
        .group_by(Enrollment.campaign_id, Enrollment.status)
    )
    for cid, state, n in (await db.execute(q)).all():
        counts.setdefault(cid, {})[state] = n
    out = []
    for c, list_name in rows:
        mine = counts.get(c.id, {})
        over = c.status != "stopped" and not mine.get("active")
        fields = ("id", "list_id", "name", "kind", "language", "steps", "created_at")
        out.append(
            CampaignOut(
                **{f: getattr(c, f) for f in fields},
                list_name=list_name,
                status="finished" if over else c.status,
                counts=mine,
            )
        )
    return out


async def _detail(db, campaign_id: UUID) -> CampaignDetail:
    found = await _campaigns(db, Campaign.id == campaign_id)
    if not found:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Campaign not found")
    done = EmailSend.status.in_(("sent", "unknown")) & EmailSend.step.is_not(None)
    # A real first email may have left before the campaign: it is found by its draft.
    mine = or_(
        EmailSend.enrollment_id == Enrollment.id,
        (Enrollment.kind == "real")
        & (EmailSend.kind == "real")
        & (EmailSend.draft_id == Enrollment.draft_id),
    )
    q = (
        select(Enrollment, Company.name, func.count(EmailSend.id), func.max(EmailSend.attempted_at))
        .join(EmailDraft, EmailDraft.id == Enrollment.draft_id)
        .join(Company, Company.id == EmailDraft.company_id)
        .outerjoin(EmailSend, mine & done)
        .where(Enrollment.campaign_id == campaign_id)
        .group_by(Enrollment.id, Company.name)
        .order_by(Company.name)
    )
    rows = (await db.execute(q)).all()
    return CampaignDetail(
        **found[0].model_dump(),
        enrollments=[
            EnrollmentOut(
                id=e.id, company_name=name, status=e.status, sent=sent, last_sent_at=last,
                next_at=e.next_at, error=e.error,
            )
            for e, name, sent, last in rows
        ],
    )  # fmt: skip


async def _get(db, campaign_id: UUID) -> Campaign:
    q = select(Campaign).where(Campaign.id == campaign_id).with_for_update()
    if (c := (await db.execute(q)).scalar_one_or_none()) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Campaign not found")
    return c


@router.get("", response_model=list[CampaignOut])
async def list_campaigns(db: TenantDB, _: CurrentPrincipal):
    return await _campaigns(db)


@router.post("", response_model=CampaignDetail, status_code=status.HTTP_201_CREATED)
async def launch(body: CampaignIn, db: TenantDB, p: Writer):
    """Creates the campaign and starts it. Only approved emails take part."""
    q = select(LeadList.id).where(LeadList.id == body.list_id)
    if (await db.execute(q)).first() is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Lead list not found")
    mailbox = await sending.load_mailbox(db)
    if body.kind == "real":
        await _require_live(db)
    else:
        try:
            await sending.check_test(db, mailbox)
        except sending.NotSendable as e:
            raise _conflict(e.code) from e
    if not mailbox.imap_host:  # follow-ups must stop on a reply, so replies must be readable
        raise _conflict("replies_not_read")
    profile = await load_profile(db)
    if profile.missing():
        raise _conflict("profile_incomplete")
    steps = [x.model_dump() for x in body.steps]
    if issues := service.text_issues(steps, body.language, profile):
        raise HTTPException(status.HTTP_409_CONFLICT, {"code": "campaign_text", "issues": issues})

    states = ("approved", "sent") if body.kind == "real" else ("approved",)
    q = (
        select(EmailDraft, Lead)
        .join(Lead, Lead.id == EmailDraft.lead_id)
        .where(
            EmailDraft.list_id == body.list_id,
            EmailDraft.language == body.language,
            EmailDraft.status.in_(states),
            Lead.status == "validated",
        )
        .order_by(Lead.rank)
        .with_for_update(of=EmailDraft)
    )
    if body.kind == "real":
        taken = select(Enrollment.draft_id).where(Enrollment.kind == "real")
        q = q.where(EmailDraft.id.not_in(taken))
    else:
        q = q.limit(service.MAX_TEST_COMPANIES)
    rows = [tuple(r) for r in (await db.execute(q)).all()]
    if body.kind == "real":
        refused = await _not_ready(db, [r for r in rows if r[0].status == "approved"])
        rows = [r for r in rows if r[0].id not in refused]
    if not rows:
        raise _conflict("nothing_to_send")
    campaign = Campaign(
        list_id=body.list_id, name=body.name, kind=body.kind, language=body.language,
        steps=steps, created_by=p.user_id,
    )  # fmt: skip
    db.add(campaign)
    await db.flush()
    await service.enroll(db, campaign, [d for d, _ in rows], p.user_id)
    await db.flush()
    return await _detail(db, campaign.id)


@router.get("/{campaign_id}", response_model=CampaignDetail)
async def get_campaign(campaign_id: UUID, db: TenantDB, _: CurrentPrincipal):
    return await _detail(db, campaign_id)


@router.post("/{campaign_id}/status", response_model=CampaignDetail)
async def change_status(campaign_id: UUID, body: CampaignStatusIn, db: TenantDB, p: Writer):
    """Pause, resume or stop for good. Checked again right before each email leaves."""
    c = await _get(db, campaign_id)
    if c.status == "stopped":
        raise _conflict("campaign_stopped")
    await service.set_status(db, c, body.status, p.user_id)
    await db.flush()
    return await _detail(db, campaign_id)


@router.post("/{campaign_id}/enrollments/{enrollment_id}/stop", response_model=CampaignDetail)
async def stop_company(campaign_id: UUID, enrollment_id: UUID, db: TenantDB, p: Writer):
    c = await _get(db, campaign_id)
    if not await service.stop_enrollment(db, c, enrollment_id, p.user_id):
        raise _conflict("already_ended")
    return await _detail(db, campaign_id)
