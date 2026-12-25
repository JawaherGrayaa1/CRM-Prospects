"""Replies to the emails this app sent: read, linked to the prospect, sorted, acted upon
(EF-52, EF-60, EF-61, EF-63).

Only messages that answer one of our emails are stored. A message belongs to one of ours when
it refers to it (In-Reply-To, References), quotes its unsubscribe link, or comes from the
address we wrote to with the same subject. Everything else in the mailbox is left alone.

Replies to a TEST email are shown and sorted like the others, but have no effect on the
company or on the exclusion list."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.db import tenant_session
from app.core.logging import get_logger
from app.models import (
    AuditLog,
    ContactPoint,
    EmailExclusion,
    EmailReply,
    EmailSend,
    Job,
    Mailbox,
)
from app.modules.campaigns import service as campaigns
from app.modules.crm import service as crm
from app.modules.jobs import queue
from app.modules.leads.pipeline import usage_event
from app.modules.replies import agent, answers, imap, parse, sorting
from app.modules.scoring.llm import LLMProvider, get_provider
from app.modules.sending import exclusions, secrets
from app.modules.sending.service import load_mailbox

log = get_logger(__name__)

BATCH = 200
MAX_PER_CHECK = 5000  # the next check goes on from there
OVERLAP = 20  # a bounce can arrive before the email it answers is committed: look again
RETRY_AFTER_ERROR = timedelta(minutes=10)  # a refused password must not lock the account
NO_ACTION_NEEDED = ("unsubscribe", "absent", "bounce")

# A mailbox is suspended above this share of wrong addresses over 30 days (EF-52). The
# minimum keeps one bad address among the first emails from stopping everything.
BOUNCE_RATE, BOUNCE_MIN = 0.03, 3


@dataclass
class Check:
    new: list[UUID] = field(default_factory=list)
    error: str | None = None


# -------------------------------------------------------------------------- reading
def server_of(m: Mailbox) -> imap.Server | None:
    password = secrets.decrypt(m.password_enc)
    if password is None or not m.imap_host:
        return None
    return imap.Server(m.imap_host, m.imap_port, m.username, password)


async def _note(tenant_id: UUID, mailbox: Mailbox, **values) -> None:
    """Records progress, unless another mailbox was connected in the meantime."""
    async with tenant_session(tenant_id) as s:
        await s.execute(
            update(Mailbox)
            .where(
                Mailbox.email == mailbox.email,
                Mailbox.username == mailbox.username,
                Mailbox.imap_host == mailbox.imap_host,
            )
            .values(**values)
        )


async def check_mailbox(tenant_id: UUID) -> Check:
    """Reads what arrived since the last check. Safe to run twice at once."""
    async with tenant_session(tenant_id) as s:
        mailbox = await load_mailbox(s)
        first = (
            await s.execute(
                select(func.min(EmailSend.attempted_at)).where(EmailSend.message_id.is_not(None))
            )
        ).scalar_one()
    if mailbox is None or not mailbox.imap_host:
        return Check()
    if first is None:  # nothing sent, so nothing in there concerns us: do not even open it
        await _note(tenant_id, mailbox, synced_at=func.now(), sync_error=None)
        return Check()
    server = server_of(mailbox)
    if server is None:
        await _note(tenant_id, mailbox, sync_error="mailbox_reconnect")
        return Check(error="mailbox_reconnect")

    out = Check()
    try:
        reader = await asyncio.to_thread(imap.Reader, server)
        try:
            await _read(tenant_id, mailbox, reader, first, out)
        finally:
            await asyncio.to_thread(reader.close)
    except imap.ImapError as e:
        log.warning("replies.read_failed", code=e.code)
        out.error = e.code
        await _note(tenant_id, mailbox, sync_error=e.code)
        return out
    await _note(tenant_id, mailbox, synced_at=func.now(), sync_error=None)
    return out


async def _read(
    tenant_id: UUID, mailbox: Mailbox, reader: imap.Reader, first: datetime, out: Check
) -> None:
    last = mailbox.sync_uid if mailbox.sync_uidvalidity == reader.uidvalidity else None
    # A day earlier: the server counts days in its own time zone.
    since = (first - timedelta(days=1)).date()
    after = max(last - OVERLAP, 0) if last else last
    uids = (await asyncio.to_thread(reader.uids, after=after, since=since))[:MAX_PER_CHECK]
    for i in range(0, len(uids), BATCH):
        batch = uids[i : i + BATCH]
        headers = await asyncio.to_thread(reader.headers, batch)
        heads = {uid: parse.head(raw) for uid, raw in headers.items()}
        async with tenant_session(tenant_id) as s:
            wanted = await _candidates(s, mailbox, heads)
        for uid in wanted:
            raw = await asyncio.to_thread(reader.message, uid)
            if raw is None:  # deleted in the meantime
                continue
            async with tenant_session(tenant_id) as s:
                if reply := await _store(s, mailbox, heads[uid], parse.parse(raw)):
                    out.new.append(reply.id)
        last = max(last or 0, batch[-1])
        await _note(tenant_id, mailbox, sync_uid=last, sync_uidvalidity=reader.uidvalidity)


async def _candidates(s: AsyncSession, mailbox: Mailbox, heads: dict[int, parse.Head]) -> list[int]:
    """Messages worth opening, judged on their headers alone."""
    ids = {h.message_id for h in heads.values()} | {r for h in heads.values() for r in h.refs}
    sent = set(
        (
            await s.execute(select(EmailSend.message_id).where(EmailSend.message_id.in_(ids)))
        ).scalars()
    )
    known = set(
        (
            await s.execute(select(EmailReply.message_id).where(EmailReply.message_id.in_(ids)))
        ).scalars()
    )
    senders = {h.from_email for h in heads.values()}
    q = select(func.lower(EmailSend.to_email)).where(func.lower(EmailSend.to_email).in_(senders))
    contacted = set((await s.execute(q.where(EmailSend.message_id.is_not(None)))).scalars())
    out = []
    for uid, h in heads.items():
        if h.ours or (h.message_id and h.message_id in sent | known):
            continue
        if h.robot or h.from_email in contacted or sent & set(h.refs):
            out.append(uid)
    return out


async def _match(
    s: AsyncSession, mailbox: Mailbox, head: parse.Head, msg: parse.Incoming
) -> EmailSend | None:
    """The email this message answers. Mail servers may rewrite our Message-ID, hence the
    other two ways."""
    ids = set(head.refs) | msg.original_ids
    recent = EmailSend.attempted_at.desc()
    if ids:
        q = select(EmailSend).where(EmailSend.message_id.in_(ids)).order_by(recent).limit(1)
        if send := (await s.execute(q)).scalar_one_or_none():
            return send
    for token in msg.tokens:
        found = secrets.read_unsubscribe_token(token)
        if found and found[0] == mailbox.tenant_id:
            q = select(EmailSend).where(EmailSend.id == found[1])
            if send := (await s.execute(q)).scalar_one_or_none():
                return send
    if head.robot:
        return None
    q = select(EmailSend).where(
        func.lower(EmailSend.to_email) == msg.from_email,
        EmailSend.message_id.is_not(None),
        EmailSend.attempted_at <= msg.received_at + timedelta(minutes=5),
    )
    subject = parse.bare_subject(msg.subject)
    for send in (await s.execute(q.order_by(recent).limit(50))).scalars():
        if subject and parse.bare_subject(send.subject) == subject:
            return send
    return None


async def _store(
    s: AsyncSession, mailbox: Mailbox, head: parse.Head, msg: parse.Incoming
) -> EmailReply | None:
    if msg.ignore:
        return None
    send = await _match(s, mailbox, head, msg)
    if send is None:
        return None
    # Our own side of the conversation, seen because it was copied to the inbox.
    if msg.from_email == mailbox.email.lower() != send.to_email.lower():
        return None
    stmt = (
        insert(EmailReply)
        .values(
            send_id=send.id,
            message_id=msg.message_id,
            from_email=msg.from_email,
            from_name=msg.from_name,
            subject=msg.subject,
            body=msg.text,
            attachments=msg.attachments,
            received_at=msg.received_at,
            bounce=msg.bounce,
        )
        .on_conflict_do_nothing(index_elements=["tenant_id", "message_id"])
        .returning(EmailReply)
    )
    reply = (await s.execute(stmt)).scalar_one_or_none()
    if reply is None:  # another check stored it first
        return None
    s.add(_audit("system", "reply.received", reply, send_id=str(send.id)))
    if msg.bounce:
        await set_category(s, reply, send, "bounce", "rules")
    elif found := sorting.obvious(msg.subject, msg.text, automatic=msg.automatic):
        await set_category(s, reply, send, found, "rules")
    elif get_provider().name == "none":
        await set_category(s, reply, send, sorting.by_phrases(msg.subject, msg.text), "rules")
    else:
        await queue.enqueue(
            s,
            "sort_reply",
            {"reply_id": str(reply.id)},
            idempotency_key=f"sort_reply:{reply.id}",
            priority=95,
        )
    return reply


# -------------------------------------------------------------------------- sorting
def _audit(actor: str, action: str, reply: EmailReply, **data) -> AuditLog:
    return AuditLog(
        actor=actor, action=action, entity="email_reply", entity_id=str(reply.id), data=data
    )


async def get_reply(
    s: AsyncSession, reply_id: UUID, *, lock: bool = False
) -> tuple[EmailReply, EmailSend] | None:
    q = (
        select(EmailReply, EmailSend)
        .join(EmailSend, EmailSend.id == EmailReply.send_id)
        .where(EmailReply.id == reply_id)
    )
    if lock:
        q = q.with_for_update(of=EmailReply)
    row = (await s.execute(q)).first()
    return tuple(row) if row else None


async def set_category(
    s: AsyncSession,
    reply: EmailReply,
    send: EmailSend,
    category: str,
    source: str,
    actor: str = "system",
) -> None:
    """The one place where the meaning of a reply takes effect, whoever decided it."""
    before = reply.category
    reply.category, reply.category_source = category, source
    if category in NO_ACTION_NEEDED and reply.handled_at is None:
        reply.handled_at, reply.handled_by = datetime.now(UTC), actor
    elif before in NO_ACTION_NEEDED and category not in NO_ACTION_NEEDED:
        reply.handled_at = reply.handled_by = None
    s.add(_audit(actor, "reply.sorted", reply, category=category, source=source, before=before))
    if category == before:
        return
    if send.kind == "real":
        await _act_on_company(s, reply, send, category, before)
    # After the mailbox may have been locked, as in campaigns: always in that order.
    if category != "absent":  # nobody has read the email yet: the sequence goes on
        ended = {"bounce": "bounced", "unsubscribe": "unsubscribed"}.get(category, "replied")
        await campaigns.stop_for_send(s, send, ended)
    await crm.follow_reply(s, reply, send, category, actor)
    if category == "interested" and reply.suggestion is None:
        await answers.suggest_soon(s, reply)
    await agent.follow_category(s, reply, actor)


async def _act_on_company(
    s: AsyncSession, reply: EmailReply, send: EmailSend, category: str, before: str | None
) -> None:
    mark = f"reply:{reply.id}"
    if category == "unsubscribe":
        for address in {send.to_email.lower(), reply.from_email}:
            await exclusions.add(s, address, "reply", mark)
    elif before == "unsubscribe":  # a person says it was a mistake
        await s.execute(
            delete(EmailExclusion).where(
                EmailExclusion.reason == "reply", EmailExclusion.created_by == mark
            )
        )
    if category == "bounce" and reply.bounce == "hard":
        await _address_is_wrong(s, send)


async def _address_is_wrong(s: AsyncSession, send: EmailSend) -> None:
    await s.execute(
        update(ContactPoint)
        .where(
            ContactPoint.kind == "email", func.lower(ContactPoint.value) == send.to_email.lower()
        )
        .values(verification="invalid")
    )
    since = datetime.now(UTC) - timedelta(days=30)
    real = (EmailSend.kind == "real", EmailSend.attempted_at > since)
    sent = (await s.execute(select(func.count()).select_from(EmailSend).where(*real))).scalar_one()
    q = (
        select(func.count(func.distinct(EmailReply.send_id)))
        .join(EmailSend, EmailSend.id == EmailReply.send_id)
        .where(*real, EmailReply.bounce == "hard")
    )
    bounced = (await s.execute(q)).scalar_one()
    if bounced < BOUNCE_MIN or bounced <= BOUNCE_RATE * sent:
        return
    stopped = await s.execute(
        update(Mailbox)
        .where(Mailbox.paused.is_(False))
        .values(paused=True, paused_reason="bounce_rate")
    )
    if stopped.rowcount:
        s.add(
            AuditLog(
                actor="system",
                action="sending.paused",
                entity="tenant",
                data={"reason": "bounce_rate", "bounced": bounced, "sent": sent},
            )
        )


async def sort_reply(tenant_id: UUID, reply_id: UUID, provider: LLMProvider | None = None) -> dict:
    """The sort_reply job: asks the model."""
    async with tenant_session(tenant_id) as s:
        row = await get_reply(s, reply_id)
    if row is None or row[0].category is not None:
        return {"skipped": True}
    reply, send = row
    settings = get_settings()
    provider = provider or get_provider(
        settings.model_copy(update={"llm_timeout_s": settings.draft_llm_timeout_s})
    )
    category, res = await sorting.by_model(
        provider, send.subject, send.body or "", reply.subject, reply.body
    )
    async with tenant_session(tenant_id) as s:
        s.add(
            usage_event(
                "ai_reply_sort",
                1,
                f"email_reply:{reply_id}",
                model=res.model,
                prompt=sorting.PROMPT_VERSION,
                input_tokens=res.input_tokens,
                output_tokens=res.output_tokens,
            )
        )
        reply, send = await get_reply(s, reply_id, lock=True)
        if reply.category is None:  # a person may have been faster
            await set_category(s, reply, send, category, "ai")
    return {"category": category}


async def sort_failed(tenant_id: UUID, reply_id: UUID, error: str) -> None:
    async with tenant_session(tenant_id) as s:
        row = await get_reply(s, reply_id, lock=True)
        if row and row[0].category is None:
            reply, send = row
            found = sorting.by_phrases(reply.subject, reply.body)
            await set_category(s, reply, send, found, "rules")


# ------------------------------------------------------------------ the endless job
async def ensure_readers(s: AsyncSession) -> None:
    """Gives every connected mailbox its reading job, if it has none."""
    await s.execute(text("SELECT ensure_reply_readers()"))


async def read_soon(s: AsyncSession) -> None:
    await s.execute(
        update(Job)
        .where(Job.kind == "read_replies", Job.status == "queued")
        .values(run_after=func.now())
    )


async def read_replies(tenant_id: UUID) -> dict:
    """The read_replies job. It never ends by itself: it asks to run again later."""
    async with tenant_session(tenant_id) as s:
        mailbox = await load_mailbox(s)
    if mailbox is None or not mailbox.imap_host:
        return {"stopped": True}
    try:
        error = (await check_mailbox(tenant_id)).error
    except Exception as e:  # one odd message must not end the job for good
        log.error("replies.check_failed", error=repr(e))
        error = "unexpected"
        await _note(tenant_id, mailbox, sync_error=error)
    wait = timedelta(seconds=get_settings().reply_check_interval_s)
    raise queue.Defer(
        datetime.now(UTC) + (max(wait, RETRY_AFTER_ERROR) if error else wait),
        error or "next_check",
    )
