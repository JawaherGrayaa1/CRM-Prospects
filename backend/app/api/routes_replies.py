"""The inbox: replies and bounces to the emails this app sent (EF-60, EF-61, EF-63)."""

from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import case, func, select

from app.api.deps import TenantDB
from app.api.schemas import (
    ReplyCategory,
    ReplyCheckOut,
    ReplyOut,
    ReplyPage,
    ReplyPatch,
)
from app.core.config import get_settings
from app.core.security import CurrentPrincipal, Writer
from app.models import AuditLog, Company, EmailDraft, EmailReply, EmailSend
from app.modules.replies import service
from app.modules.scoring.llm import get_provider
from app.modules.sending.service import load_mailbox

router = APIRouter(tags=["replies"])


def _joined():
    return (
        select(EmailReply, EmailSend, Company.name, EmailDraft.list_id)
        .join(EmailSend, EmailSend.id == EmailReply.send_id)
        .outerjoin(Company, Company.id == EmailSend.company_id)
        .outerjoin(EmailDraft, EmailDraft.id == EmailSend.draft_id)
    )


def _out(reply: EmailReply, send: EmailSend, company: str | None, list_id: UUID | None) -> ReplyOut:
    own = {
        "test": send.kind == "test",
        "company_name": company,
        "company_id": send.company_id,
        "list_id": list_id,
        "sent_to": send.to_email,
        "sent_subject": send.subject,
        "sent_body": send.body,
        "sent_at": send.attempted_at,
    }
    return ReplyOut(**{f: getattr(reply, f) for f in ReplyOut.model_fields if f not in own}, **own)


async def _one(db, reply_id: UUID) -> ReplyOut:
    row = (await db.execute(_joined().where(EmailReply.id == reply_id))).first()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Reply not found")
    return _out(*row)


@router.get("/replies", response_model=ReplyPage)
async def list_replies(
    db: TenantDB,
    _: CurrentPrincipal,
    category: ReplyCategory | None = None,
    todo: bool = False,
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
    ):
        q, total = q.where(condition), total.where(condition)
    q = (
        q.order_by(EmailReply.received_at.desc(), EmailReply.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    m = await load_mailbox(db)
    return ReplyPage(
        items=[_out(*r) for r in (await db.execute(q)).all()],
        total=(await db.execute(total)).scalar_one(),
        counts={k: n for k, n, _w in rows},
        todo=sum(w for _k, _n, w in rows),
        reading=bool(m and m.imap_host),
        mailbox=m.email if m else None,
        synced_at=m.synced_at if m else None,
        sync_error=m.sync_error if m else None,
        ai=get_provider(get_settings()).name != "none",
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
