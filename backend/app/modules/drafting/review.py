"""What is wrong with a draft right now. Shared by the review screen and by the sending
stage, which asks again just before each email leaves."""

from __future__ import annotations

from collections import defaultdict
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import ContactPoint, EmailDraft
from app.modules.drafting import guardrails
from app.modules.drafting.profile import SenderProfile
from app.modules.leads.contacts import usable_emails
from app.modules.sending import exclusions


async def emails_by_company(
    s: AsyncSession, company_ids: list[UUID]
) -> dict[UUID, list[ContactPoint]]:
    by_company: dict[UUID, list[ContactPoint]] = defaultdict(list)
    if company_ids:
        q = select(ContactPoint).where(
            ContactPoint.company_id.in_(company_ids), ContactPoint.kind == "email"
        )
        for cp in (await s.execute(q)).scalars():
            by_company[cp.company_id].append(cp)
    return defaultdict(list, {cid: usable_emails(cps) for cid, cps in by_company.items()})


def draft_issues(
    draft: EmailDraft, profile: SenderProfile, emails: list[ContactPoint], excluded: set[str]
) -> list[guardrails.Issue]:
    """Always computed from the current text, profile, contacts and exclusion list, so never
    stale."""
    if draft.status in ("pending", "failed", "sent"):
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
    elif exclusions.matches(excluded, recipient.value):
        issues.append(guardrails.Issue("excluded", "block", recipient.value))
    elif recipient.label == "personal":
        issues.append(guardrails.Issue("personal_mailbox", "warn", recipient.value))
    return issues
