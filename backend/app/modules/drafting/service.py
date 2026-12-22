"""The draft_email job: one job per draft, so each retries on its own and a long batch
never exceeds the job time limit, even on a slow local model."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import tenant_session
from app.core.logging import get_logger
from app.models import AuditLog, Company, ContactPoint, EmailDraft, Lead, LeadList
from app.modules.drafting.profile import load_profile
from app.modules.drafting.writer import company_facts, write_from_template, write_with_ai
from app.modules.jobs import queue
from app.modules.leads.contacts import usable_emails
from app.modules.leads.pipeline import (
    ENRICH_TTL,
    Deps,
    read_websites,
    refresh_confidence,
    save_website_results,
    usage_event,
)
from app.modules.places.text import domain_of
from app.modules.scoring.llm import get_provider

log = get_logger(__name__)

# After searches (100): a batch of drafts must not hold back a new search.
PRIORITY = 110


async def enqueue_draft(s: AsyncSession, draft: EmailDraft) -> None:
    await queue.enqueue(
        s,
        "draft_email",
        {"draft_id": str(draft.id), "version": draft.version},
        idempotency_key=f"draft:{draft.id}:{draft.version}",
        priority=PRIORITY,
    )


def _current(draft_id: UUID, version: int):
    """Matches the draft only while this job is still the one that should write it."""
    return (
        EmailDraft.id == draft_id,
        EmailDraft.version == version,
        EmailDraft.status == "pending",
    )


async def _contacts(s: AsyncSession, company_id: UUID) -> list[ContactPoint]:
    q = select(ContactPoint).where(ContactPoint.company_id == company_id)
    return list((await s.execute(q)).scalars())


async def _read_site_if_unknown(
    deps: Deps, tenant_id: UUID, company: Company, contacts: list[ContactPoint], draft_id: UUID
) -> None:
    """Searches only read sites of companies lacking an email, so most validated leads
    have no website text yet. Reading it now is what makes the email specific (EF-31)."""
    if not deps.settings.crawler_enabled or company.website_summary:
        return
    if company.enriched_at and company.enriched_at > datetime.now(UTC) - ENRICH_TTL:
        return
    site = next((c.value for c in contacts if c.kind == "website" and domain_of(c.value)), None)
    if not site:
        return
    try:
        rows, results = await read_websites(
            deps, [(company.id, site, company.domain)], tenant_id, None
        )
    except Exception as e:  # an unreadable site only makes the email less specific
        log.warning("draft.website_failed", draft_id=str(draft_id), error=repr(e))
        return
    async with tenant_session(tenant_id) as s:
        await save_website_results(s, rows, results, f"email_draft:{draft_id}")


async def generate_draft(
    tenant_id: UUID, draft_id: UUID, version: int, deps: Deps | None = None
) -> dict:
    deps = deps or Deps()
    async with tenant_session(tenant_id) as s:
        row = (
            await s.execute(
                select(EmailDraft, Lead, Company, LeadList.icp_snapshot)
                .join(Lead, Lead.id == EmailDraft.lead_id)
                .join(Company, Company.id == EmailDraft.company_id)
                .join(LeadList, LeadList.id == EmailDraft.list_id)
                .where(*_current(draft_id, version))
            )
        ).first()
        if row is None:
            return {"skipped": "superseded"}
        draft, lead, company, icp = row
        if lead.status != "validated":
            draft.status = "failed"
            draft.error = "lead_not_validated"
            return {"skipped": "lead_not_validated"}
        profile = await load_profile(s)
        contacts = await _contacts(s, company.id)

    provider = deps.llm or get_provider(
        deps.settings.model_copy(update={"llm_timeout_s": deps.settings.draft_llm_timeout_s})
    )
    use_ai = provider.name != "none"
    if use_ai:  # the template does not use website text
        await _read_site_if_unknown(deps, tenant_id, company, contacts, draft_id)

    async with tenant_session(tenant_id) as s:
        company = (await s.execute(select(Company).where(Company.id == company.id))).scalar_one()
        contacts = await _contacts(s, company.id)
        refresh_confidence(contacts)
        emails = usable_emails(contacts)
    facts = company_facts(company, icp, lead.ai_reason)

    # No transaction is held open while the model writes.
    if use_ai:
        written = await write_with_ai(provider, profile, facts, draft.language, draft.instructions)
    else:
        written = write_from_template(profile, facts, draft.language)

    async with tenant_session(tenant_id) as s:
        if use_ai:  # the calls were made, whether or not the result is still wanted
            s.add(
                usage_event(
                    "ai_draft",
                    1,
                    f"email_draft:{draft_id}",
                    model=written.model,
                    prompt=written.prompt_version,
                    calls=written.calls,
                    input_tokens=written.input_tokens,
                    output_tokens=written.output_tokens,
                )
            )
        known = {e.value for e in emails}
        res = await s.execute(
            update(EmailDraft)
            .where(*_current(draft_id, version))
            .values(
                status="draft",
                subject=written.subject,
                body=written.body,
                origin=written.origin,
                model=written.model,
                prompt_version=written.prompt_version,
                context={"company": facts, "facts_used": written.facts_used},
                # keep a recipient chosen by the reviewer
                to_email=draft.to_email
                if draft.to_email in known
                else (emails[0].value if emails else None),
                error=None,
                generated_at=func.now(),
            )
        )
        if res.rowcount == 0:
            return {"skipped": "superseded"}
        s.add(
            AuditLog(
                actor="system",
                action="email_draft.generated",
                entity="email_draft",
                entity_id=str(draft_id),
                data={
                    "version": version,
                    "origin": written.origin,
                    "model": written.model,
                    "prompt": written.prompt_version,
                },
            )
        )
    return {"origin": written.origin}


async def mark_draft_failed(tenant_id: UUID, draft_id: UUID, version: int, error: str) -> None:
    async with tenant_session(tenant_id) as s:
        await s.execute(
            update(EmailDraft)
            .where(*_current(draft_id, version))
            .values(status="failed", error=error[:1000])
        )
