"""Email drafting: sender profile, drafts for validated leads, review (EF-01, EF-41 to 44).
Nothing here sends an email: "approved" means ready for the sending stage."""

from collections import defaultdict
from dataclasses import asdict
from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from app.api.deps import TenantDB
from app.api.schemas import (
    DraftBatchIn,
    DraftBatchOut,
    DraftOut,
    DraftPage,
    DraftPatch,
    DraftRegenerate,
    DraftReview,
    DraftStatus,
    SenderProfileOut,
)
from app.core.config import get_settings
from app.core.security import CurrentPrincipal, Principal, Writer
from app.models import AuditLog, Company, ContactPoint, EmailDraft, Lead, LeadList
from app.modules.drafting import guardrails
from app.modules.drafting.profile import SenderProfile, load_profile, save_profile
from app.modules.drafting.service import enqueue_draft
from app.modules.drafting.writer import footer
from app.modules.leads.contacts import usable_emails
from app.modules.scoring.llm import get_provider

router = APIRouter(tags=["email-drafts"])

MAX_BATCH = 200


def _audit(p: Principal, action: str, draft: EmailDraft, **data) -> AuditLog:
    return AuditLog(
        actor=p.user_id,
        action=action,
        entity="email_draft",
        entity_id=str(draft.id),
        data={"version": draft.version, **data},
    )


# ------------------------------------------------------------------ sender profile
def _profile_out(profile: SenderProfile) -> SenderProfileOut:
    return SenderProfileOut(
        **profile.model_dump(),
        missing_fields=profile.missing(),
        ai_provider=get_provider(get_settings()).name,
    )


@router.get("/settings/messaging", response_model=SenderProfileOut)
async def get_messaging(db: TenantDB, _: CurrentPrincipal):
    return _profile_out(await load_profile(db))


@router.put("/settings/messaging", response_model=SenderProfileOut)
async def put_messaging(body: SenderProfile, db: TenantDB, p: Writer):
    if not {"admin", "manager"} & set(p.roles):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only a manager or admin can change this")
    await save_profile(db, body)
    db.add(AuditLog(actor=p.user_id, action="messaging.updated", entity="tenant"))
    return _profile_out(body)


# -------------------------------------------------------------------------- drafts
async def _emails_by_company(db, company_ids: list[UUID]) -> dict[UUID, list[ContactPoint]]:
    by_company: dict[UUID, list[ContactPoint]] = defaultdict(list)
    if company_ids:
        q = select(ContactPoint).where(
            ContactPoint.company_id.in_(company_ids), ContactPoint.kind == "email"
        )
        for cp in (await db.execute(q)).scalars():
            by_company[cp.company_id].append(cp)
    return defaultdict(list, {cid: usable_emails(cps) for cid, cps in by_company.items()})


def _issues(
    draft: EmailDraft, profile: SenderProfile, emails: list[ContactPoint]
) -> list[guardrails.Issue]:
    """Always computed from the current text, profile and contacts, so never stale."""
    if draft.status in ("pending", "failed"):
        return []
    issues = guardrails.check(
        draft.subject,
        draft.body,
        language=draft.language,
        profile=profile,
        company=draft.context.get("company") or {},
        instructions=draft.instructions,
    )
    if missing := profile.missing():
        issues.append(guardrails.Issue("profile_incomplete", "block", ", ".join(missing)))
    recipient = next((e for e in emails if e.value == draft.to_email), None)
    if recipient is None:
        issues.append(guardrails.Issue("no_recipient", "block"))
    elif recipient.label == "personal":
        issues.append(guardrails.Issue("personal_mailbox", "warn", recipient.value))
    return issues


def _out(
    draft: EmailDraft,
    lead: Lead,
    company: Company,
    profile: SenderProfile,
    emails: list[ContactPoint],
) -> DraftOut:
    recipient = next((e for e in emails if e.value == draft.to_email), None)
    computed = {
        "company_name": company.name,
        "lead_rank": lead.rank,
        "lead_score": lead.score,
        "lead_status": lead.status,
        "selection_reasons": [
            *([lead.ai_reason] if lead.ai_reason else []),
            *lead.breakdown.get("reasons", []),
        ],
        "facts_used": draft.context.get("facts_used") or [],
        "email_options": [{"value": e.value, "label": e.label} for e in emails],
        "issues": [asdict(i) for i in _issues(draft, profile, emails)],
        "footer": footer(profile, draft.language, recipient.provenance if recipient else []),
    }
    fields = {f: getattr(draft, f) for f in DraftOut.model_fields if f not in computed}
    return DraftOut(**fields, **computed)


def _joined():
    return (
        select(EmailDraft, Lead, Company)
        .join(Lead, Lead.id == EmailDraft.lead_id)
        .join(Company, Company.id == EmailDraft.company_id)
    )


async def _get(db, draft_id: UUID, *, lock: bool = False):
    q = _joined().where(EmailDraft.id == draft_id)
    if lock:
        q = q.with_for_update(of=EmailDraft)
    row = (await db.execute(q)).first()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Draft not found")
    return row


def _require_current(draft: EmailDraft, version: int) -> None:
    """Nobody edits or approves a text other than the one on their screen."""
    if draft.version != version or draft.status == "pending":
        raise HTTPException(status.HTTP_409_CONFLICT, "The draft changed, reload it")


async def _one_out(db, draft: EmailDraft, lead: Lead, company: Company) -> DraftOut:
    emails = await _emails_by_company(db, [company.id])
    return _out(draft, lead, company, await load_profile(db), emails[company.id])


async def _require_list(db, list_id: UUID) -> None:
    if (await db.execute(select(LeadList.id).where(LeadList.id == list_id))).first() is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Lead list not found")


@router.post(
    "/lead-lists/{list_id}/drafts",
    response_model=DraftBatchOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def create_drafts(list_id: UUID, body: DraftBatchIn, db: TenantDB, p: Writer):
    """Queues one draft per validated lead that has an email and no draft yet. Safe to call
    again after validating more leads: existing drafts are never touched."""
    await _require_list(db, list_id)
    profile = await load_profile(db)
    if missing := profile.missing():
        raise HTTPException(
            status.HTTP_409_CONFLICT, {"code": "profile_incomplete", "missing": missing}
        )
    q = select(Lead).where(Lead.list_id == list_id, Lead.status == "validated").order_by(Lead.rank)
    if body.lead_ids is not None:
        q = q.where(Lead.id.in_(body.lead_ids))
    leads = (await db.execute(q)).scalars().all()
    company_ids = [lead.company_id for lead in leads]
    emails = await _emails_by_company(db, company_ids)
    drafted = (
        await db.execute(
            select(EmailDraft.lead_id, EmailDraft.company_id, EmailDraft.list_id).where(
                EmailDraft.company_id.in_(company_ids),
                (EmailDraft.list_id == list_id) | (EmailDraft.status != "rejected"),
            )
        )
    ).all()
    here = {d.lead_id for d in drafted if d.list_id == list_id}
    elsewhere = {d.company_id for d in drafted if d.list_id != list_id}

    out = DraftBatchOut()
    todo: list[Lead] = []
    for lead in leads:
        if lead.id in here:
            out.already_drafted += 1
        elif lead.company_id in elsewhere:  # one company, one first email (EF-34)
            out.drafted_in_other_list += 1
        elif not emails[lead.company_id]:
            out.without_email += 1
        elif len(todo) >= MAX_BATCH:
            out.over_limit += 1
        else:
            todo.append(lead)
    if todo:
        # Two people clicking at once: the second insert finds the row and does nothing.
        created = await db.execute(
            insert(EmailDraft)
            .values(
                [
                    {
                        "list_id": list_id,
                        "lead_id": lead.id,
                        "company_id": lead.company_id,
                        "language": body.language or profile.default_language,
                        "instructions": body.instructions,
                        "to_email": emails[lead.company_id][0].value,
                        "created_by": p.user_id,
                    }
                    for lead in todo
                ]
            )
            .on_conflict_do_nothing(index_elements=[EmailDraft.lead_id])
            .returning(EmailDraft)
        )
        for draft in created.scalars().all():
            await enqueue_draft(db, draft)
            out.queued += 1
    db.add(
        AuditLog(
            actor=p.user_id,
            action="email_drafts.requested",
            entity="lead_list",
            entity_id=str(list_id),
            data=out.model_dump(),
        )
    )
    return out


@router.get("/lead-lists/{list_id}/drafts", response_model=DraftPage)
async def list_drafts(
    list_id: UUID,
    db: TenantDB,
    _: CurrentPrincipal,
    status_: DraftStatus | None = Query(None, alias="status"),
    limit: int = Query(200, ge=1, le=500),
    offset: int = Query(0, ge=0),
):
    await _require_list(db, list_id)
    counts = dict(
        (
            await db.execute(
                select(EmailDraft.status, func.count())
                .where(EmailDraft.list_id == list_id)
                .group_by(EmailDraft.status)
            )
        ).all()
    )
    q = _joined().where(EmailDraft.list_id == list_id)
    if status_:
        q = q.where(EmailDraft.status == status_)
    rows = (await db.execute(q.order_by(Lead.rank).limit(limit).offset(offset))).all()
    emails = await _emails_by_company(db, [c.id for _, _, c in rows])
    profile = await load_profile(db)
    return DraftPage(
        items=[_out(d, lead, c, profile, emails[c.id]) for d, lead, c in rows],
        total=counts.get(status_, 0) if status_ else sum(counts.values()),
        counts=counts,
    )


@router.get("/drafts/{draft_id}", response_model=DraftOut)
async def get_draft(draft_id: UUID, db: TenantDB, _: CurrentPrincipal):
    return await _one_out(db, *await _get(db, draft_id))


@router.patch("/drafts/{draft_id}", response_model=DraftOut)
async def edit_draft(draft_id: UUID, body: DraftPatch, db: TenantDB, p: Writer):
    """Editing an approved or rejected draft puts it back to review."""
    draft, lead, company = await _get(db, draft_id, lock=True)
    _require_current(draft, body.version)
    changes = body.model_dump(exclude_none=True, exclude={"version"})
    if "to_email" in changes:
        options = (await _emails_by_company(db, [company.id]))[company.id]
        if changes["to_email"] not in {e.value for e in options}:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "The recipient must be one of the company's known emails",
            )
    changed = [k for k, v in changes.items() if getattr(draft, k) != v]
    if changed:
        for k in changed:
            setattr(draft, k, changes[k])
        draft.version += 1
        draft.status = "draft"
        draft.error = None
        draft.edited_by, draft.edited_at = p.user_id, datetime.now(UTC)
        draft.reviewed_by = draft.reviewed_at = None
        db.add(_audit(p, "email_draft.edited", draft, fields=changed))
        await db.flush()
    return await _one_out(db, draft, lead, company)


@router.post(
    "/drafts/{draft_id}/regenerate",
    response_model=DraftOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def regenerate_draft(draft_id: UUID, body: DraftRegenerate, db: TenantDB, p: Writer):
    """Writes the email again, replacing the text. Also the way out of a stuck draft: the
    version changes, so whatever job was running for it no longer counts."""
    draft, lead, company = await _get(db, draft_id, lock=True)
    if lead.status != "validated":
        raise HTTPException(status.HTTP_409_CONFLICT, "The lead is no longer validated")
    draft.version += 1
    draft.status = "pending"
    draft.instructions = body.instructions
    if body.language:
        draft.language = body.language
    draft.error = draft.edited_by = draft.edited_at = None
    draft.reviewed_by = draft.reviewed_at = None
    await db.flush()
    await enqueue_draft(db, draft)
    db.add(_audit(p, "email_draft.regenerated", draft, instructions=body.instructions))
    return await _one_out(db, draft, lead, company)


@router.post("/drafts/{draft_id}/review", response_model=DraftOut)
async def review_draft(draft_id: UUID, body: DraftReview, db: TenantDB, p: Writer):
    draft, lead, company = await _get(db, draft_id, lock=True)
    _require_current(draft, body.version)
    if body.decision == "approved":
        if lead.status != "validated":
            raise HTTPException(status.HTTP_409_CONFLICT, "The lead is no longer validated")
        if draft.status == "failed":
            raise HTTPException(status.HTTP_409_CONFLICT, "The draft has no text yet")
        emails = (await _emails_by_company(db, [company.id]))[company.id]
        if blocked := guardrails.blocking(_issues(draft, await load_profile(db), emails)):
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                {"code": "guardrails", "issues": [asdict(i) for i in blocked]},
            )
    draft.status = body.decision
    draft.reviewed_by, draft.reviewed_at = p.user_id, datetime.now(UTC)
    db.add(_audit(p, f"email_draft.{body.decision}", draft))
    await db.flush()
    return await _one_out(db, draft, lead, company)
