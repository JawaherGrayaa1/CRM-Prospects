"""Figures of the general dashboard (screen E02, EF-80). Read only.

Emails to companies and test emails are never added together. Until a first email has left for
a company, the figures are those of the tests, and the page says so."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import String, and_, cast, func, or_, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    AuditLog,
    Company,
    EmailDraft,
    EmailReply,
    EmailSend,
    Enrollment,
    LeadList,
    Mailbox,
    Opportunity,
)

WEEKS = 8
EVENTS = 8
DEFAULT_TIMEZONE = "Africa/Tunis"

LEFT = EmailSend.status.in_(("sent", "unknown"))
# First emails and follow-ups; an answer to a reply has no step.
PROSPECTING = and_(LEFT, EmailSend.step.is_not(None))
# What a person answered. An unsubscribe is counted apart, as on the campaign pages.
ANSWERED = EmailReply.category.not_in(("bounce", "absent", "unsubscribe"))


@dataclass
class Figures:
    sent: int
    contacted: int
    replied: int
    opportunities: int


@dataclass
class Event:
    type: str
    at: datetime
    count: int = 1
    company: str | None = None
    list_id: UUID | None = None
    list_name: str | None = None
    detail: str | None = None  # category of a reply, or why a send was blocked


async def shown_kind(s: AsyncSession) -> str:
    q = select(EmailSend.kind).where(LEFT).group_by(EmailSend.kind)
    return "test" if set((await s.execute(q)).scalars()) == {"test"} else "real"


async def timezone(s: AsyncSession) -> ZoneInfo:
    found = (await s.execute(select(Mailbox.timezone))).scalar_one_or_none()
    return ZoneInfo(found or DEFAULT_TIMEZONE)


async def figures(s: AsyncSession, kind: str, start: datetime, end: datetime) -> Figures:
    """Replies are counted for the companies written to in the period, whenever they came."""
    q = (
        select(
            func.count(EmailSend.id.distinct()),
            func.count(EmailSend.company_id.distinct()),
            func.count(EmailSend.company_id.distinct()).filter(EmailReply.id.is_not(None)),
        )
        .outerjoin(EmailReply, and_(EmailReply.send_id == EmailSend.id, ANSWERED))
        .where(
            PROSPECTING,
            EmailSend.kind == kind,
            EmailSend.attempted_at >= start,
            EmailSend.attempted_at < end,
        )
    )
    sent, contacted, replied = (await s.execute(q)).one()
    q = select(func.count(Opportunity.id)).where(
        Opportunity.kind == kind,
        Opportunity.open,  # closed: the reply did not mean "interested" after all
        Opportunity.created_at >= start,
        Opportunity.created_at < end,
    )
    return Figures(sent, contacted, replied, (await s.execute(q)).scalar_one())


async def replies_by_week(
    s: AsyncSession, kind: str, now: datetime, tz: ZoneInfo
) -> list[tuple[date, int]]:
    """Monday of each week, oldest first; the last one is the current week."""
    today = now.astimezone(tz).date()
    monday = today - timedelta(days=today.weekday())
    weeks = [monday - timedelta(weeks=i) for i in reversed(range(WEEKS))]
    week = func.date_trunc("week", func.timezone(tz.key, EmailReply.received_at))
    q = (
        select(week, func.count())
        .join(EmailSend, EmailSend.id == EmailReply.send_id)
        .where(
            ANSWERED,
            EmailSend.kind == kind,
            EmailReply.received_at >= datetime.combine(weeks[0], time(), tz),
        )
        .group_by(week)
    )
    found = {at.date(): n for at, n in (await s.execute(q)).all()}
    return [(w, found.get(w, 0)) for w in weeks]


async def contacted_by_campaign(s: AsyncSession, ids: list[UUID]) -> dict[UUID, int]:
    # A real first email may have left before the campaign: it is found by its draft.
    mine = or_(
        EmailSend.enrollment_id == Enrollment.id,
        and_(
            Enrollment.kind == "real",
            EmailSend.kind == "real",
            EmailSend.draft_id == Enrollment.draft_id,
        ),
    )
    q = (
        select(Enrollment.campaign_id, func.count(Enrollment.id.distinct()))
        .join(EmailSend, and_(mine, PROSPECTING))
        .where(Enrollment.campaign_id.in_(ids))
        .group_by(Enrollment.campaign_id)
    )
    return {cid: n for cid, n in (await s.execute(q)).all()}


# ------------------------------------------------------------------- recent activity
async def activity(s: AsyncSession, kind: str, tz: ZoneInfo) -> list[Event]:
    events = [
        *await _sent(s, kind, tz),
        *await _replies(s, kind),
        *await _blocked(s, kind),
        *await _to_validate(s),
        *await _unsubscribed(s, kind),
    ]
    return sorted(events, key=lambda e: e.at, reverse=True)[:EVENTS]


async def _sent(s: AsyncSession, kind: str, tz: ZoneInfo) -> list[Event]:
    """One line per day, so that a day of sending does not hide everything else."""
    day = func.date_trunc("day", func.timezone(tz.key, EmailSend.attempted_at))
    follow_up = EmailSend.step > 0
    at = func.max(EmailSend.attempted_at)
    q = (
        select(follow_up, at, func.count())
        .where(PROSPECTING, EmailSend.kind == kind, EmailSend.attempted_at.is_not(None))
        .group_by(day, follow_up)
        .order_by(at.desc())
        .limit(EVENTS)
    )
    return [
        Event("follow_up" if again else "sent", when, n)
        for again, when, n in (await s.execute(q)).all()
    ]


async def _replies(s: AsyncSession, kind: str) -> list[Event]:
    q = (
        select(EmailReply.received_at, EmailReply.category, Company.name)
        .join(EmailSend, EmailSend.id == EmailReply.send_id)
        .outerjoin(Company, Company.id == EmailSend.company_id)
        .where(EmailSend.kind == kind, or_(ANSWERED, EmailReply.category.is_(None)))
        .order_by(EmailReply.received_at.desc())
        .limit(EVENTS)
    )
    return [
        Event("reply", at, company=name, detail=category)
        for at, category, name in (await s.execute(q)).all()
    ]


async def _blocked(s: AsyncSession, kind: str) -> list[Event]:
    """Follow-ups that failed and, for companies, refused first emails and the suspension of
    the mailbox."""
    q = (
        select(Enrollment.ended_at, Enrollment.error, Company.name, EmailDraft.list_id)
        .join(EmailDraft, EmailDraft.id == Enrollment.draft_id)
        .join(Company, Company.id == EmailDraft.company_id)
        .where(Enrollment.kind == kind, Enrollment.status == "failed")
        .order_by(Enrollment.ended_at.desc())
        .limit(EVENTS)
    )
    if kind == "real":  # a refused first email is in the log below
        q = q.where(Enrollment.next_step > 0)
    rows = [tuple(r) for r in (await s.execute(q)).all()]
    paused = []
    if kind == "real":
        q = (
            select(AuditLog, Company.name, EmailDraft.list_id)
            .outerjoin(EmailSend, cast(EmailSend.id, String) == AuditLog.entity_id)
            .outerjoin(Company, Company.id == EmailSend.company_id)
            .outerjoin(EmailDraft, EmailDraft.id == EmailSend.draft_id)
            .where(AuditLog.action.in_(("email.refused", "sending.paused")))
            .order_by(AuditLog.created_at.desc())
            .limit(EVENTS)
        )
        for entry, name, list_id in (await s.execute(q)).all():
            why = entry.data.get("reason")  # none when a person suspended the mailbox
            if entry.action == "sending.paused":
                paused.append(Event("paused", entry.created_at, detail=why))
            else:
                rows.append((entry.created_at, why, name, list_id))
    # Only the code: the words of the mail server that may follow are not for the screen.
    return paused + [
        Event("blocked", at, company=name, list_id=list_id, detail=(why or "").split(": ")[0])
        for at, why, name, list_id in rows
    ]


async def _to_validate(s: AsyncSession) -> list[Event]:
    at = func.max(func.coalesce(EmailDraft.generated_at, EmailDraft.created_at))
    q = (
        select(at, func.count(), LeadList.id, LeadList.name)
        .join(LeadList, LeadList.id == EmailDraft.list_id)
        .where(EmailDraft.status == "draft")
        .group_by(LeadList.id)
        .order_by(at.desc())
        .limit(EVENTS)
    )
    return [
        Event("to_validate", when, n, list_id=list_id, list_name=name)
        for when, n, list_id, name in (await s.execute(q)).all()
    ]


async def _unsubscribed(s: AsyncSession, kind: str) -> list[Event]:
    """By link or by reply, in a campaign or not: one line per company, at its first request."""
    asked = [
        select(EmailSend.company_id, EmailReply.received_at.label("at"))
        .join(EmailReply, EmailReply.send_id == EmailSend.id)
        .where(EmailSend.kind == kind, EmailReply.category == "unsubscribe"),
        select(EmailDraft.company_id, Enrollment.ended_at)
        .join(Enrollment, Enrollment.draft_id == EmailDraft.id)
        .where(
            Enrollment.kind == kind,
            Enrollment.status == "unsubscribed",
            Enrollment.error.is_(None),  # otherwise: already on the exclusion list
        ),
    ]
    if kind == "real":  # the link of a test is not logged
        asked.append(
            select(EmailSend.company_id, AuditLog.created_at)
            .join(AuditLog, AuditLog.entity_id == cast(EmailSend.id, String))
            .where(AuditLog.action == "email.unsubscribed")
        )
    each = union_all(*asked).subquery()
    at = func.min(each.c.at)
    q = (
        select(at, Company.name)
        .join(Company, Company.id == each.c.company_id)
        .group_by(Company.id)
        .order_by(at.desc())
        .limit(EVENTS)
    )
    return [Event("unsubscribed", when, company=name) for when, name in (await s.execute(q)).all()]


def periods(
    now: datetime, days: int
) -> tuple[tuple[datetime, datetime], tuple[datetime, datetime]]:
    """The last `days` days, and as many days just before."""
    now = now.astimezone(UTC)
    start = now - timedelta(days=days)
    return (start, now), (start - timedelta(days=days), start)
