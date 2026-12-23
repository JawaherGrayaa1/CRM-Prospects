"""Sending. Two paths that never mix:

- a TEST email goes to the tenant's own test address, whatever company the draft is for;
- a REAL email goes to the company, only when the deployment is in "live" mode, and only
  through the queue, where every rule is checked again just before it leaves (EF-56).

A real email is attempted at most once: its row is committed as "sending" before the
connection opens, so a crash can lose an email but never send it twice."""

from __future__ import annotations

import random
from datetime import UTC, datetime, time, timedelta
from email.utils import parseaddr
from ipaddress import ip_address
from urllib.parse import urlsplit
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.db import tenant_session
from app.core.logging import get_logger
from app.models import (
    AuditLog,
    Company,
    ContactPoint,
    EmailDraft,
    EmailSend,
    HtmlSignatureRow,
    Lead,
    Mailbox,
    SenderLogo,
)
from app.modules.drafting import guardrails
from app.modules.drafting.profile import SenderProfile, load_profile
from app.modules.drafting.review import draft_issues, emails_by_company
from app.modules.drafting.writer import footer
from app.modules.jobs import queue
from app.modules.leads.pipeline import usage_event
from app.modules.places.text import FREE_MAIL_DOMAINS
from app.modules.sending import exclusions, render, secrets, smtp
from app.modules.sending.html_signature import HtmlSignature
from app.modules.sending.logo import Logo

log = get_logger(__name__)

PRIORITY = 120  # after searches and drafting
PAUSE_RECHECK = timedelta(minutes=2)
UNSUBSCRIBE_PATH = "/api/v1/unsubscribe/"


class NotSendable(Exception):
    def __init__(self, code: str, detail: str = ""):
        super().__init__(code)
        self.code, self.detail = code, detail


# ------------------------------------------------------------------------- settings
async def load_logo(s: AsyncSession) -> Logo | None:
    row = (await s.execute(select(SenderLogo))).scalar_one_or_none()
    return Logo(row.png, row.width, row.height) if row else None


async def load_html_signature(s: AsyncSession) -> HtmlSignature | None:
    row = (await s.execute(select(HtmlSignatureRow))).scalar_one_or_none()
    return HtmlSignature(row.html, row.plain, row.images, row.warnings) if row else None


async def load_mailbox(s: AsyncSession, *, lock: bool = False) -> Mailbox | None:
    q = select(Mailbox)
    return (await s.execute(q.with_for_update() if lock else q)).scalar_one_or_none()


def server_of(m: Mailbox) -> smtp.Server:
    password = secrets.decrypt(m.password_enc)
    if password is None:
        raise NotSendable("mailbox_reconnect")
    return smtp.Server(m.host, m.port, m.security, m.username, password)


def _public_https(url: str) -> bool:
    parts = urlsplit(url)
    host = parts.hostname or ""
    if parts.scheme != "https" or "." not in host or host.endswith((".local", ".localhost")):
        return False
    try:
        return ip_address(host).is_global
    except ValueError:
        return True


def live_blockers(mailbox: Mailbox | None) -> list[str]:
    """Why companies cannot be written to at the moment; empty when they can."""
    s = get_settings()
    out = []
    if s.sending_mode != "live":
        out.append("mode_not_live")
    if not _public_https(s.public_url):  # the unsubscribe link would not work
        out.append("public_url")
    if mailbox is None:
        out.append("no_mailbox")
    elif mailbox.paused:
        out.append("paused")
    return out


async def is_prospect_address(s: AsyncSession, email: str, sender: str) -> bool:
    """The test address must not be a way round the block on writing to companies: refused if
    it is a prospect's address, or at a prospect's own domain. Mail providers belong to
    nobody, and a colleague of `sender` is fine even when the tenant's own company was found
    by a search."""
    email = email.strip().lower()
    domain = email.rpartition("@")[2]
    known = select(ContactPoint.id).where(
        ContactPoint.kind == "email", func.lower(ContactPoint.value) == email
    )
    if (await s.execute(known.limit(1))).first() is not None:
        return True
    if domain in FREE_MAIL_DOMAINS or domain == sender.strip().lower().rpartition("@")[2]:
        return False
    owned = select(Company.id).where(func.lower(Company.domain) == domain)
    return (await s.execute(owned.limit(1))).first() is not None


# ------------------------------------------------------------------------ rendering
def _unsubscribe_url(tenant_id: UUID, send_id: UUID) -> str:
    base = get_settings().public_url.rstrip("/")
    return base + UNSUBSCRIBE_PATH + secrets.unsubscribe_token(tenant_id, send_id)


async def _footer(s: AsyncSession, draft: EmailDraft, profile: SenderProfile) -> dict:
    emails = (await emails_by_company(s, [draft.company_id]))[draft.company_id]
    recipient = next((e for e in emails if e.value == draft.to_email), None)
    return footer(profile, draft.language, recipient.provenance if recipient else [])


async def signature(
    s: AsyncSession, profile: SenderProfile, *, rtl: bool, cid_domain: str | None = None
) -> tuple[str, list[tuple[str, bytes]]]:
    """The signature's HTML and the pictures to attach: the client's own file if there is one,
    otherwise the logo beside the contact lines. Without `cid_domain` the pictures are written
    into the HTML, for display on screen."""
    uploaded = await load_html_signature(s)
    logo = None if uploaded else await load_logo(s)
    pngs = uploaded.images if uploaded else [logo.png] if logo else []
    if cid_domain:
        images = [(render.new_cid(cid_domain), png) for png in pngs]
        sources = [f"cid:{cid[1:-1]}" for cid, _ in images]
    else:
        images, sources = [], [render.data_uri(png) for png in pngs]
    if uploaded:
        html = f'<div style="margin-top:24px">{uploaded.with_images(sources)}</div>'
    else:
        html = render.signature_html(profile, logo, sources[0] if sources else "", rtl)
    return html, images


async def preview(s: AsyncSession, draft: EmailDraft) -> render.Rendered:
    profile = await load_profile(s)
    html, _ = await signature(s, profile, rtl=draft.language == "ar")
    return render.render(
        subject=draft.subject,
        body=draft.body,
        language=draft.language,
        footer=await _footer(s, draft, profile),
        signature=html,
        unsubscribe_url="#",
    )


async def message(
    s: AsyncSession,
    draft: EmailDraft,
    mailbox: Mailbox,
    send_id: UUID,
    *,
    to: str,
    subject: str,
    body: str | None = None,
    thread: list[str] | None = None,
):
    """`body` and `thread` (earlier Message-IDs) are for follow-ups."""
    profile = await load_profile(s)
    html, images = await signature(
        s, profile, rtl=draft.language == "ar", cid_domain=mailbox.email.rpartition("@")[2]
    )
    url = _unsubscribe_url(mailbox.tenant_id, send_id)
    r = render.render(
        subject=subject,
        body=draft.body if body is None else body,
        language=draft.language,
        footer=await _footer(s, draft, profile),
        signature=html,
        unsubscribe_url=url,
    )
    return render.build_message(
        r,
        sender=(mailbox.from_name or profile.company_name, mailbox.email),
        to=to,
        images=images,
        unsubscribe_url=url,
        now=datetime.now(UTC),
        thread=thread or [],
    )


async def deliver(server: smtp.Server, msg, send: EmailSend) -> None:
    """The one place an email leaves from: the last check does not depend on any caller."""
    mode = get_settings().sending_mode
    if mode == "off" or (send.kind != "test" and mode != "live"):
        raise NotSendable("sending_off")
    if parseaddr(msg["To"])[1] != send.to_email:
        raise NotSendable("wrong_recipient")
    await smtp.send(server, msg, send.from_email, send.to_email)


# ----------------------------------------------------------------------------- test
async def check_test(s: AsyncSession, mailbox: Mailbox | None) -> None:
    """Every rule about where and how many test emails may go."""
    if get_settings().sending_mode == "off":
        raise NotSendable("sending_off")
    if mailbox is None:
        raise NotSendable("no_mailbox")
    if not mailbox.test_recipient:
        raise NotSendable("no_test_recipient")
    if await is_prospect_address(s, mailbox.test_recipient, mailbox.email):
        raise NotSendable("test_recipient_is_prospect", mailbox.test_recipient)
    day_ago = datetime.now(UTC) - timedelta(days=1)
    q = select(func.count()).where(EmailSend.kind == "test", EmailSend.attempted_at > day_ago)
    if (await s.execute(q)).scalar_one() >= get_settings().test_sends_per_day:
        raise NotSendable("test_limit")


async def send_test(s: AsyncSession, draft: EmailDraft, company: Company, actor: str) -> EmailSend:
    """Sends the draft, exactly as the company would get it, to the test address."""
    mailbox = await load_mailbox(s, lock=True)
    await check_test(s, mailbox)
    if not draft.subject.strip() or not draft.body.strip():
        raise NotSendable("empty")

    send = EmailSend(
        id=uuid4(),
        kind="test",
        draft_id=draft.id,
        draft_version=draft.version,
        company_id=draft.company_id,
        status="sent",
        from_email=mailbox.email,
        to_email=mailbox.test_recipient,
        language=draft.language,
        subject=f"[Test – {company.name}] {draft.subject}"[:300],
        body=draft.body,
        attempted_at=datetime.now(UTC),
        created_by=actor,
    )
    msg = await message(s, draft, mailbox, send.id, to=send.to_email, subject=send.subject)
    send.message_id = msg["Message-ID"]
    await deliver(server_of(mailbox), msg, send)
    s.add(send)
    s.add(_audit(actor, "email.test_sent", send))
    await s.flush()
    return send


def _audit(actor: str, action: str, send: EmailSend, **data) -> AuditLog:
    return AuditLog(
        actor=actor,
        action=action,
        entity="email_send",
        entity_id=str(send.id),
        data={
            "draft_id": str(send.draft_id),
            "version": send.draft_version,
            "to": send.to_email,
            **data,
        },
    )


# ---------------------------------------------------------------------- real emails
async def queue_send(s: AsyncSession, draft: EmailDraft, actor: str) -> EmailSend:
    """The caller holds the draft row and has checked that it is approved."""
    send = EmailSend(
        kind="real",
        draft_id=draft.id,
        draft_version=draft.version,
        company_id=draft.company_id,
        status="queued",
        to_email=draft.to_email,
        language=draft.language,
        subject=draft.subject,
        body=draft.body,
        created_by=actor,
    )
    s.add(send)
    draft.status, draft.error = "sending", None
    await s.flush()
    await queue.enqueue(
        s,
        "send_email",
        {"send_id": str(send.id)},
        idempotency_key=f"send:{send.id}",
        priority=PRIORITY,
    )
    s.add(_audit(actor, "email.queued", send))
    return send


async def cancel_send(s: AsyncSession, draft: EmailDraft, actor: str) -> bool:
    """False when it is too late: the email is leaving or has left."""
    send = await _send_of(s, draft)
    if send is None or send.status != "queued":
        return False
    send.status = "cancelled"
    draft.status = "approved"
    s.add(_audit(actor, "email.cancelled", send))
    return True


async def _send_of(s: AsyncSession, draft: EmailDraft) -> EmailSend | None:
    q = (
        select(EmailSend)
        .where(
            EmailSend.draft_id == draft.id,
            EmailSend.kind == "real",
            EmailSend.status.in_(("queued", "sending")),
        )
        .with_for_update()
    )
    return (await s.execute(q)).scalar_one_or_none()


def next_slot(m: Mailbox, now: datetime, sent_today: int, last: datetime | None) -> datetime:
    """`now` if an email may leave at once, otherwise when to look again: working days and
    hours of the tenant, daily limit, and a pause after the previous email (EF-03, EF-50)."""
    tz = ZoneInfo(m.timezone)
    local = now.astimezone(tz)
    day = local.date()
    if sent_today >= m.daily_limit or local.hour >= m.hour_end:
        day += timedelta(days=1)
    while day.weekday() >= 5:
        day += timedelta(days=1)
    opening = datetime.combine(day, time(m.hour_start), tz)
    if local < opening:
        return opening.astimezone(UTC) + timedelta(seconds=random.randint(0, 900))
    if last and now - last < timedelta(seconds=get_settings().sending_gap_min_s):
        return last + timedelta(
            seconds=random.randint(
                get_settings().sending_gap_min_s, get_settings().sending_gap_max_s
            )
        )
    return now


async def _activity(s: AsyncSession, m: Mailbox, now: datetime) -> tuple[int, datetime | None]:
    midnight = datetime.combine(
        now.astimezone(ZoneInfo(m.timezone)).date(), time(), ZoneInfo(m.timezone)
    )
    real = EmailSend.kind == "real"
    count = select(func.count()).where(real, EmailSend.attempted_at >= midnight)
    last = select(func.max(EmailSend.attempted_at)).where(real)
    return (await s.execute(count)).scalar_one(), (await s.execute(last)).scalar_one()


async def free_slot(s: AsyncSession, m: Mailbox, now: datetime) -> datetime:
    return next_slot(m, now, *await _activity(s, m, now))


async def sent_today(s: AsyncSession, m: Mailbox) -> int:
    return (await _activity(s, m, datetime.now(UTC)))[0]


async def _locked(s: AsyncSession, send_id: UUID) -> tuple[EmailSend, EmailDraft] | None:
    """Locks the draft, then the send: the same order as the API, so they never deadlock."""
    q = select(EmailDraft).join(EmailSend, EmailSend.draft_id == EmailDraft.id)
    draft = (
        await s.execute(q.where(EmailSend.id == send_id).with_for_update(of=EmailDraft))
    ).scalar_one_or_none()
    if draft is None:
        return None
    q = select(EmailSend).where(EmailSend.id == send_id).with_for_update()
    return (await s.execute(q)).scalar_one(), draft


def _refuse(s: AsyncSession, send: EmailSend, draft: EmailDraft, code: str, detail="") -> dict:
    send.status = "failed"
    send.error = f"{code}: {detail}" if detail else code
    draft.status, draft.error = "approved", send.error
    s.add(_audit("system", "email.refused", send, reason=send.error))
    return {"refused": code}


async def send_queued(tenant_id: UUID, send_id: UUID) -> dict:
    """The send_email job."""
    from app.modules.campaigns import service as campaigns  # it sends through this module

    async with tenant_session(tenant_id) as s:
        # Locking the mailbox makes the limits exact with several workers.
        mailbox = await load_mailbox(s, lock=True)
        row = await _locked(s, send_id)
        if row is None:
            return {"skipped": "gone"}
        send, draft = row
        if send.status == "sending":  # a worker died half-way through
            _mark_unknown(s, send, draft, "worker stopped")
            return {"unknown": True}
        if send.status != "queued":
            return {"skipped": send.status}

        blockers = live_blockers(mailbox)
        if hard := [b for b in blockers if b != "paused"]:
            return _refuse(s, send, draft, hard[0])
        now = datetime.now(UTC)
        if blockers:
            raise queue.Defer(now + PAUSE_RECHECK, "paused")

        if await campaigns.paused_first_email(s, send):
            raise queue.Defer(now + PAUSE_RECHECK, "paused")

        lead = (await s.execute(select(Lead).where(Lead.id == draft.lead_id))).scalar_one()
        if draft.version != send.draft_version or draft.to_email != send.to_email:
            return _refuse(s, send, draft, "draft_changed")
        if lead.status != "validated":
            return _refuse(s, send, draft, "lead_not_validated")
        emails = (await emails_by_company(s, [draft.company_id]))[draft.company_id]
        issues = draft_issues(draft, await load_profile(s), emails, await exclusions.load(s))
        if blocked := guardrails.blocking(issues):
            return _refuse(s, send, draft, blocked[0].code, blocked[0].detail)

        slot = await free_slot(s, mailbox, now)
        if slot > now:
            raise queue.Defer(slot, "schedule")
        try:
            server = server_of(mailbox)
        except NotSendable as e:
            return _refuse(s, send, draft, e.code)
        send.from_email = mailbox.email
        msg = await message(s, draft, mailbox, send.id, to=send.to_email, subject=draft.subject)
        send.status, send.attempted_at = "sending", now
        send.message_id = msg["Message-ID"]

    error: Exception | None = None
    try:
        await deliver(server, msg, send)
    except (NotSendable, smtp.SmtpError, smtp.DeliveryUnknown) as e:
        error = e

    async with tenant_session(tenant_id) as s:
        send, draft = await _locked(s, send_id)
        if isinstance(error, smtp.DeliveryUnknown):
            _mark_unknown(s, send, draft, str(error))
            return {"unknown": True}
        if isinstance(error, smtp.SmtpError) and error.temporary:
            send.status, send.attempted_at, send.error = "queued", None, str(error)
        elif error:
            return _refuse(s, send, draft, error.code, error.detail)
        else:
            send.status, send.error = "sent", None
            draft.status, draft.error = "sent", None
            s.add(usage_event("email_sent", 1, f"email_send:{send_id}"))
            s.add(_audit("system", "email.sent", send, message_id=send.message_id))
    if error:
        raise error  # the queue tries again later
    return {"sent": True}


def _mark_unknown(s: AsyncSession, send: EmailSend, draft: EmailDraft, why: str) -> None:
    send.status, send.error = "unknown", why
    draft.status, draft.error = "sent", "delivery_unknown"
    s.add(_audit("system", "email.delivery_unknown", send, reason=why))


async def mark_send_failed(tenant_id: UUID, send_id: UUID, error: str) -> None:
    async with tenant_session(tenant_id) as s:
        row = await _locked(s, send_id)
        if row and row[0].status == "queued":
            _refuse(s, *row, row[0].error or error[:300])
        elif row and row[0].status == "sending":
            _mark_unknown(s, *row, error[:300])
