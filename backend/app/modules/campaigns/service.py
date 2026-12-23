"""Campaigns: the first email of a list's approved drafts, then follow-ups on a schedule
(EF-12, EF-40, EF-46, EF-58).

One job per company carries it from step to step. Just before each follow-up the job reads the
mailbox, so nobody who answered a minute ago is chased; if the mailbox cannot be read, the
follow-up waits. A TEST campaign sends everything to the tenant's test address and counts a
day as a minute. A REAL first email goes through the normal sending queue; follow-ups obey the
same rules (live mode, limits, hours, exclusions, validated lead)."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import tenant_session
from app.models import (
    AuditLog,
    Campaign,
    Company,
    EmailDraft,
    EmailReply,
    EmailSend,
    Enrollment,
    Job,
    Lead,
    Mailbox,
)
from app.modules.drafting import guardrails
from app.modules.drafting.profile import SenderProfile, load_profile
from app.modules.drafting.review import emails_by_company
from app.modules.jobs import queue
from app.modules.leads.pipeline import usage_event
from app.modules.sending import exclusions, smtp
from app.modules.sending import service as sending

MAX_TEST_COMPANIES = 3
SOON = timedelta(minutes=1)
RETRY = timedelta(minutes=10)
DELIVERED = ("sent",)
_VARIABLE = re.compile(r"\{\{\s*(societe|mon_entreprise)\s*\}\}", re.I)


def fill(body: str, company: str, profile: SenderProfile) -> str:
    values = {"societe": company, "mon_entreprise": profile.company_name}
    return _VARIABLE.sub(lambda m: values[m.group(1).lower()], body)


def text_issues(steps: list[dict], language: str, profile: SenderProfile) -> list[dict]:
    """What blocks each follow-up text. Unknown variables show up as placeholders."""
    out = []
    for i, step in enumerate(steps, 1):
        found = guardrails.check(
            "x",
            fill(step["body"], "Exemple", profile),
            language=language,
            profile=profile,
            company={},
        )
        out += [{"step": i, "code": x.code, "detail": x.detail} for x in guardrails.blocking(found)]
    return out


def delay(kind: str, days: int) -> timedelta:
    return timedelta(minutes=days) if kind == "test" else timedelta(days=days)


def _audit(actor: str, action: str, entity: str, entity_id: UUID, **data) -> AuditLog:
    return AuditLog(actor=actor, action=action, entity=entity, entity_id=str(entity_id), data=data)


# ------------------------------------------------------------------------- launching
async def enroll(
    s: AsyncSession, campaign: Campaign, drafts: list[EmailDraft], actor: str
) -> list[Enrollment]:
    """`drafts` are locked and were checked by the caller."""
    out = []
    for draft in drafts:
        e = Enrollment(campaign_id=campaign.id, draft_id=draft.id, kind=campaign.kind)
        s.add(e)
        await s.flush()
        if campaign.kind == "real" and draft.status == "approved":
            send = await sending.queue_send(s, draft, actor)
            send.enrollment_id = e.id
        await queue.enqueue(
            s,
            "campaign_step",
            {"enrollment_id": str(e.id)},
            idempotency_key=f"campaign:{e.id}",
            priority=sending.PRIORITY,
        )
        out.append(e)
    s.add(
        _audit(
            actor, "campaign.launched", "campaign", campaign.id,
            kind=campaign.kind, companies=len(out),
        )
    )  # fmt: skip
    return out


# -------------------------------------------------------------------------- stopping
async def stop_for_send(s: AsyncSession, send: EmailSend, status: str) -> None:
    """A reply, a bounce or an unsubscribe ends the sequence it belongs to (EF-46). This
    cannot be switched off."""
    mine = [Enrollment.id == send.enrollment_id]
    if send.kind == "real":  # the first email may have left before the campaign existed
        mine.append(and_(Enrollment.kind == "real", Enrollment.draft_id == send.draft_id))
    await _end(s, or_(*mine), status)


async def _end(s: AsyncSession, which, status: str, error: str | None = None) -> int:
    res = await s.execute(
        update(Enrollment)
        .where(which, Enrollment.status == "active")
        .values(status=status, error=error, next_at=None, ended_at=func.now())
    )
    return res.rowcount


async def _cancel_first_emails(s: AsyncSession, which, actor: str) -> None:
    q = (
        select(EmailDraft)
        .join(EmailSend, EmailSend.draft_id == EmailDraft.id)
        .where(EmailSend.enrollment_id.in_(which), EmailSend.status == "queued")
        .order_by(EmailDraft.id)
        .with_for_update(of=EmailDraft)
    )
    for draft in (await s.execute(q)).scalars().all():
        await sending.cancel_send(s, draft, actor)


async def stop_enrollment(
    s: AsyncSession, campaign: Campaign, enrollment_id: UUID, actor: str
) -> bool:
    which = and_(Enrollment.id == enrollment_id, Enrollment.campaign_id == campaign.id)
    await _cancel_first_emails(s, select(Enrollment.id).where(which), actor)
    s.add(_audit(actor, "campaign.company_stopped", "enrollment", enrollment_id))
    return bool(await _end(s, which, "stopped"))


async def set_status(s: AsyncSession, campaign: Campaign, status: str, actor: str) -> None:
    campaign.status = status
    s.add(_audit(actor, f"campaign.{status}", "campaign", campaign.id))
    mine = select(Enrollment.id).where(Enrollment.campaign_id == campaign.id)
    if status == "active":
        keys = [f"campaign:{i}" for i in (await s.execute(mine)).scalars()]
        await s.execute(
            update(Job)
            .where(Job.idempotency_key.in_(keys), Job.status == "queued")
            .values(run_after=func.now())
        )
    elif status == "stopped":
        await _cancel_first_emails(s, mine, actor)
        await _end(s, Enrollment.campaign_id == campaign.id, "stopped")


async def paused_first_email(s: AsyncSession, send: EmailSend) -> bool:
    """Asked by the sending queue: is this first email part of a paused campaign?"""
    if send.enrollment_id is None:
        return False
    q = (
        select(Campaign.status)
        .join(Enrollment, Enrollment.campaign_id == Campaign.id)
        .where(Enrollment.id == send.enrollment_id)
    )
    return (await s.execute(q)).scalar_one() == "paused"


# --------------------------------------------------------------------------- the job
async def _load(s: AsyncSession, enrollment_id: UUID, *, lock: bool = False):
    q = (
        select(Enrollment, Campaign)
        .join(Campaign, Campaign.id == Enrollment.campaign_id)
        .where(Enrollment.id == enrollment_id)
    )
    if lock:
        q = q.with_for_update(of=Enrollment).execution_options(populate_existing=True)
    return (await s.execute(q)).first()


async def run_step(tenant_id: UUID, enrollment_id: UUID) -> dict:
    """The campaign_step job: sends the next email if it is due, then waits for the next."""
    from app.modules.replies import service as replies  # it stops campaigns, so it imports us

    async with tenant_session(tenant_id) as s:
        row = await _load(s, enrollment_id)
        if row is None or row[0].status != "active":
            return {"ended": row[0].status if row else "gone"}
        e, campaign = row
        now = datetime.now(UTC)
        if campaign.status == "paused":
            raise queue.Defer(now + SOON, "paused")
        if e.next_at and e.next_at > now:
            raise queue.Defer(e.next_at, "schedule")
        if e.next_step == 0 and e.kind == "real":
            until = await _after_first_email(s, e, campaign)
            if isinstance(until, dict):
                return until
        else:
            until = None
    if until:  # raised here, once the step is committed
        raise queue.Defer(until, "schedule")
    if e.next_step > 0 and (await replies.check_mailbox(tenant_id)).error:
        raise queue.Defer(datetime.now(UTC) + RETRY, "replies_unreadable")
    return await _send(tenant_id, enrollment_id)


async def _after_first_email(s: AsyncSession, e: Enrollment, campaign: Campaign) -> dict | datetime:
    """The sending queue handles a real first email; here we only wait for it."""
    draft = (await s.execute(select(EmailDraft).where(EmailDraft.id == e.draft_id))).scalar_one()
    if draft.status == "sending":
        raise queue.Defer(datetime.now(UTC) + SOON, "first_email")
    q = (
        select(EmailSend)
        .where(EmailSend.draft_id == e.draft_id, EmailSend.kind == "real", EmailSend.step == 0)
        .order_by(EmailSend.created_at.desc())
        .limit(1)
    )
    first = (await s.execute(q)).scalar_one_or_none()
    if first is None or first.status not in DELIVERED:
        error = "not_sent"
        if first:
            error = "delivery_unknown" if first.status == "unknown" else first.error or error
        await _end(s, Enrollment.id == e.id, "failed", error)
        return {"failed": error}
    until = _advance(e, campaign, max(first.attempted_at, e.created_at))
    return until or {"finished": True}


def _advance(e: Enrollment, campaign: Campaign, sent_at: datetime) -> datetime | None:
    e.next_step += 1
    if e.next_step > len(campaign.steps):
        e.status, e.next_at, e.ended_at = "finished", None, datetime.now(UTC)
    else:
        days = campaign.steps[e.next_step - 1]["delay_days"]
        e.next_at = sent_at + delay(e.kind, days)
    return e.next_at


async def _refusal(
    s: AsyncSession, e: Enrollment, draft: EmailDraft, mailbox: Mailbox, to: str
) -> tuple[str, str] | None:
    """(status, reason) when nothing more may be sent to this company."""
    if e.kind == "test":
        return None  # checked by sending.check_test
    lead = (await s.execute(select(Lead).where(Lead.id == draft.lead_id))).scalar_one()
    known = {c.value for c in (await emails_by_company(s, [draft.company_id]))[draft.company_id]}
    if exclusions.matches(await exclusions.load(s), to):
        return "unsubscribed", "excluded"
    if lead.status != "validated":
        return "stopped", "lead_not_validated"
    if to not in known:
        return "bounced", "no_recipient"
    return None


async def _send(tenant_id: UUID, enrollment_id: UUID) -> dict:
    mine = Enrollment.id == enrollment_id
    async with tenant_session(tenant_id) as s:
        # Mailbox first, then enrollment: the same order everywhere.
        mailbox = await sending.load_mailbox(s, lock=True)
        e, campaign = await _load(s, enrollment_id, lock=True)
        if e.status != "active":  # answered in the meantime
            return {"ended": e.status}
        now = datetime.now(UTC)
        if campaign.status == "paused":
            raise queue.Defer(now + SOON, "paused")
        earlier = (
            await s.execute(
                select(EmailSend)
                .where(EmailSend.enrollment_id == e.id)
                .order_by(EmailSend.step, EmailSend.created_at)
            )
        ).scalars()
        previous = [x for x in earlier if x.status != "cancelled" and x.status != "failed"]
        if any(x.status == "sending" for x in previous):  # a worker died half-way through
            for x in previous:
                if x.status == "sending":
                    x.status, x.error = "unknown", "worker stopped"
            await _end(s, mine, "failed", "delivery_unknown")
            return {"unknown": True}
        waiting = (
            select(EmailReply.id)
            .join(EmailSend, EmailSend.id == EmailReply.send_id)
            .where(
                EmailReply.category.is_(None),
                EmailSend.kind == e.kind,
                or_(
                    EmailSend.enrollment_id == e.id,
                    and_(EmailSend.kind == "real", EmailSend.draft_id == e.draft_id),
                ),
            )
        )
        if (await s.execute(waiting.limit(1))).first():  # an answer is still being sorted
            raise queue.Defer(now + SOON, "reply_being_sorted")

        draft, company = (
            await s.execute(
                select(EmailDraft, Company)
                .join(Company, Company.id == EmailDraft.company_id)
                .where(EmailDraft.id == e.draft_id)
            )
        ).one()
        first = next((x for x in previous if x.step == 0), None)
        if e.kind == "real" and first is None:
            q = select(EmailSend).where(
                EmailSend.draft_id == draft.id, EmailSend.kind == "real", EmailSend.step == 0,
                EmailSend.status.in_(DELIVERED),
            )  # fmt: skip
            first = (await s.execute(q.limit(1))).scalar_one_or_none()
        if e.next_step > 0 and first is None:
            await _end(s, mine, "failed", "not_sent")
            return {"failed": "not_sent"}

        profile = await load_profile(s)
        try:
            if e.kind == "test":
                await sending.check_test(s, mailbox)
                to = mailbox.test_recipient
            else:
                blockers = sending.live_blockers(mailbox)
                if blockers == ["paused"]:
                    raise queue.Defer(now + SOON, "paused")
                if blockers:
                    raise sending.NotSendable(blockers[0])
                to = first.to_email
            server = sending.server_of(mailbox)
        except sending.NotSendable as x:
            await _end(s, mine, "failed", x.code)
            return {"failed": x.code}
        if profile.missing():
            await _end(s, mine, "failed", "profile_incomplete")
            return {"failed": "profile_incomplete"}
        if refused := await _refusal(s, e, draft, mailbox, to):
            await _end(s, mine, *refused)
            return {"refused": refused[1]}
        if e.kind == "real":
            slot = await sending.free_slot(s, mailbox, now)
            if slot > now:
                raise queue.Defer(slot, "schedule")

        if e.next_step == 0:
            body = draft.body
            subject = f"[Test – {company.name}] {draft.subject}"[:300]
        else:
            body = fill(campaign.steps[e.next_step - 1]["body"], company.name, profile)
            subject = f"Re: {first.subject}"[:300]
        send = EmailSend(
            id=uuid4(),
            kind=e.kind,
            draft_id=draft.id,
            draft_version=draft.version,
            company_id=draft.company_id,
            enrollment_id=e.id,
            step=e.next_step,
            status="sending",
            from_email=mailbox.email,
            to_email=to,
            language=draft.language,
            subject=subject,
            body=body,
            attempted_at=now,
            created_by="campaign",
        )
        thread = ([first] if first else []) + [x for x in previous if x.step]
        thread = [x.message_id for x in thread if x.message_id]
        msg = await sending.message(
            s, draft, mailbox, send.id, to=to, subject=subject, body=body, thread=thread
        )
        send.message_id = msg["Message-ID"]
        s.add(send)

    error: Exception | None = None
    try:
        await sending.deliver(server, msg, send)
    except (sending.NotSendable, smtp.SmtpError, smtp.DeliveryUnknown) as x:
        error = x

    async with tenant_session(tenant_id) as s:
        e, campaign = await _load(s, enrollment_id, lock=True)
        send = (await s.execute(select(EmailSend).where(EmailSend.id == send.id))).scalar_one()
        until, reason = None, "schedule"
        if isinstance(error, smtp.DeliveryUnknown):
            send.status, send.error = "unknown", str(error)[:300]
            await _end(s, mine, "failed", "delivery_unknown")
        elif error:
            send.status, send.error, send.attempted_at = "failed", str(error)[:300], None
            if isinstance(error, smtp.SmtpError) and error.temporary:
                until, reason = datetime.now(UTC) + RETRY, error.code
            else:
                await _end(s, mine, "failed", error.code)
        else:
            send.status = "sent"
            s.add(_audit("system", "campaign.email_sent", "email_send", send.id, step=send.step))
            if send.kind == "real":
                s.add(usage_event("email_sent", 1, f"email_send:{send.id}"))
            if e.status == "active":  # an answer may have come while this one was leaving
                until = _advance(e, campaign, send.attempted_at)
    if until:
        raise queue.Defer(until, reason)
    return {"step": send.step, "status": send.status}


async def step_failed(tenant_id: UUID, enrollment_id: UUID, error: str) -> None:
    async with tenant_session(tenant_id) as s:
        await _end(s, Enrollment.id == enrollment_id, "failed", "unexpected")
