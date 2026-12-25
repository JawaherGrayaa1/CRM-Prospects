"""The inbox: replies and bounces to the emails this app sent (EF-60, EF-61, EF-63)."""

from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import case, func, select

from app.api.deps import TenantDB
from app.api.schemas import (
    AnswerIn,
    AnswerOut,
    NextStepIn,
    ReplyCategory,
    ReplyCheckOut,
    ReplyOut,
    ReplyPage,
    ReplyPatch,
)
from app.core.config import get_settings
from app.core.db import tenant_session
from app.core.security import CurrentPrincipal, Writer
from app.models import AuditLog, Company, EmailDraft, EmailReply, EmailSend, Opportunity
from app.modules.replies import agent, answers, service
from app.modules.scoring.llm import get_provider
from app.modules.sending import service as sending
from app.modules.sending import smtp
from app.modules.sending.service import load_mailbox

router = APIRouter(tags=["replies"])


def _joined():
    return (
        select(EmailReply, EmailSend, Company.name, EmailDraft.list_id, Opportunity.id)
        .join(EmailSend, EmailSend.id == EmailReply.send_id)
        .outerjoin(Company, Company.id == EmailSend.company_id)
        .outerjoin(EmailDraft, EmailDraft.id == EmailSend.draft_id)
        .outerjoin(
            Opportunity,
            (Opportunity.company_id == EmailSend.company_id)
            & (Opportunity.kind == EmailSend.kind)
            & Opportunity.open,
        )
    )


async def _outs(db, rows) -> list[ReplyOut]:
    q = (
        select(EmailSend)
        .where(
            EmailSend.reply_id.in_([r.id for r, *_ in rows]),
            EmailSend.status.in_(("sent", "unknown")),
        )
        .order_by(EmailSend.attempted_at)
    )
    given: dict[UUID, list[AnswerOut]] = {}
    for x in (await db.execute(q)).scalars():
        given.setdefault(x.reply_id, []).append(
            AnswerOut(
                body=x.body or "", to_email=x.to_email, sent_at=x.attempted_at,
                sent_by=x.created_by, uncertain=x.status == "unknown",
            )
        )  # fmt: skip
    mailbox = await load_mailbox(db)
    blockers = sending.live_blockers(mailbox)
    out = []
    for reply, send, company, list_id, opportunity_id in rows:
        test = send.kind == "test"
        own = {
            "test": test,
            "company_name": company,
            "company_id": send.company_id,
            "list_id": list_id,
            "sent_to": send.to_email,
            "sent_subject": send.subject,
            "sent_body": send.body,
            "sent_at": send.attempted_at,
            "answers": given.get(reply.id, []),
            "answer_to": (mailbox and mailbox.test_recipient) if test else reply.from_email,
            "answer_blocked": None if test or not blockers else blockers[0],
            "opportunity_id": opportunity_id,
        }
        fields = [f for f in ReplyOut.model_fields if f not in own]
        out.append(ReplyOut(**{f: getattr(reply, f) for f in fields}, **own))
    return out


async def _one(db, reply_id: UUID) -> ReplyOut:
    row = (await db.execute(_joined().where(EmailReply.id == reply_id))).first()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Reply not found")
    return (await _outs(db, [row]))[0]


@router.get("/replies", response_model=ReplyPage)
async def list_replies(
    db: TenantDB,
    _: CurrentPrincipal,
    category: ReplyCategory | None = None,
    todo: bool = False,
    planned: bool = False,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    # A reply still being sorted counts as "other".
    kind = func.coalesce(EmailReply.category, "other")
    waiting = func.sum(case((EmailReply.handled_at.is_(None), 1), else_=0))
    rows = (await db.execute(select(kind, func.count(), waiting).group_by(kind))).all()
    q, total = _joined(), select(func.count()).select_from(EmailReply)
    for condition in (
        *([kind == category] if category else []),
        *([EmailReply.handled_at.is_(None)] if todo else []),
        *([EmailReply.follow_up_at.is_not(None)] if planned else []),
    ):
        q, total = q.where(condition), total.where(condition)
    q = (
        q.order_by(EmailReply.received_at.desc(), EmailReply.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    waits = select(func.count()).where(EmailReply.follow_up_at.is_not(None))
    m = await load_mailbox(db)
    return ReplyPage(
        items=await _outs(db, (await db.execute(q)).all()),
        total=(await db.execute(total)).scalar_one(),
        counts={k: n for k, n, _w in rows},
        todo=sum(w for _k, _n, w in rows),
        planned=(await db.execute(waits)).scalar_one(),
        reading=bool(m and m.imap_host),
        mailbox=m.email if m else None,
        synced_at=m.synced_at if m else None,
        sync_error=m.sync_error if m else None,
        ai=get_provider(get_settings()).name != "none",
        agent=agent.available(),
    )


@router.post("/replies/check", response_model=ReplyCheckOut)
async def check_now(p: Writer):
    """Reads the mailbox at once instead of waiting for the next round. Uses its own short
    transactions: none stays open while the mail server answers."""
    result = await service.check_mailbox(p.tenant_id)
    if result.error:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, {"code": f"read_{result.error}"})
    return ReplyCheckOut(new=len(result.new))


@router.get("/replies/{reply_id}", response_model=ReplyOut)
async def get_reply(reply_id: UUID, db: TenantDB, _: CurrentPrincipal):
    return await _one(db, reply_id)


@router.patch("/replies/{reply_id}", response_model=ReplyOut)
async def edit_reply(reply_id: UUID, body: ReplyPatch, db: TenantDB, p: Writer):
    """Corrects the category, or marks the reply as dealt with."""
    row = await service.get_reply(db, reply_id, lock=True)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Reply not found")
    reply, send = row
    if body.category:
        if "bounce" in (body.category, reply.category):  # a fact, not an opinion
            raise HTTPException(status.HTTP_409_CONFLICT, {"code": "bounce_is_final"})
        await service.set_category(db, reply, send, body.category, "person", p.user_id)
    if body.handled is not None:
        reply.handled_at = datetime.now(UTC) if body.handled else None
        reply.handled_by = p.user_id if body.handled else None
        db.add(
            AuditLog(
                actor=p.user_id,
                action="reply.handled" if body.handled else "reply.reopened",
                entity="email_reply",
                entity_id=str(reply.id),
            )
        )
    await db.flush()
    return await _one(db, reply_id)


@router.post("/replies/{reply_id}/suggestion", response_model=ReplyOut)
async def suggest_answer(reply_id: UUID, db: TenantDB, _: Writer):
    """Asks for a (new) suggested answer. It is only a text: nothing is sent."""
    row = await service.get_reply(db, reply_id, lock=True)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Reply not found")
    if row[0].category in answers.NEVER_ANSWERED:
        raise HTTPException(status.HTTP_409_CONFLICT, {"code": "no_answer_wanted"})
    if (row[0].suggestion or {}).get("status") != "writing":
        await answers.suggest_soon(db, row[0])
        await db.flush()
    return await _one(db, reply_id)


@router.post("/replies/{reply_id}/decision", response_model=ReplyOut)
async def ask_agent(reply_id: UUID, db: TenantDB, _: Writer):
    """Asks the agent for a (new) next step. It only proposes: nothing is carried out."""
    row = await service.get_reply(db, reply_id, lock=True)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Reply not found")
    reply, _send = row
    if not agent.available():
        raise HTTPException(status.HTTP_409_CONFLICT, {"code": "agent_off"})
    if reply.category is None or reply.category in agent.SETTLED or reply.follow_up_at:
        raise HTTPException(status.HTTP_409_CONFLICT, {"code": "nothing_to_decide"})
    await agent.decide_soon(db, reply)
    await db.flush()
    return await _one(db, reply_id)


@router.post("/replies/{reply_id}/next-step", response_model=ReplyOut)
async def take_next_step(reply_id: UUID, body: NextStepIn, db: TenantDB, p: Writer):
    """Carries out the step a person approved or picked. No email is ever sent here."""
    row = await service.get_reply(db, reply_id, lock=True)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Reply not found")
    try:
        await agent.take(db, *row, body.action, body.date, p.user_id)
    except agent.NotAllowed as e:
        raise HTTPException(status.HTTP_409_CONFLICT, {"code": e.code}) from e
    await db.flush()
    return await _one(db, reply_id)


@router.post("/replies/{reply_id}/answer", response_model=ReplyOut)
async def send_answer(reply_id: UUID, body: AnswerIn, p: Writer):
    """Sends the answer a person has read. To the test address for a test reply; to a company
    in live mode only."""
    try:
        if not await answers.send_answer(p.tenant_id, reply_id, body.body, p.user_id):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Reply not found")
    except sending.NotSendable as e:
        detail = {"code": e.code, "detail": e.detail}
        raise HTTPException(status.HTTP_409_CONFLICT, detail) from e
    except (smtp.SmtpError, smtp.DeliveryUnknown) as e:
        code = "delivery_unknown" if isinstance(e, smtp.DeliveryUnknown) else e.code
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, {"code": code}) from e
    async with tenant_session(p.tenant_id) as db:
        return await _one(db, reply_id)
