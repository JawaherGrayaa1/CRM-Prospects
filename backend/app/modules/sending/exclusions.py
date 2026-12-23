"""Who must never be written to (EF-04, §9.2): one list per tenant, for every campaign."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import EmailExclusion


def matches(excluded: set[str], email: str) -> bool:
    """An excluded domain also covers its subdomains."""
    email = email.strip().lower()
    labels = email.rpartition("@")[2].split(".")
    return email in excluded or any(".".join(labels[i:]) in excluded for i in range(len(labels)))


async def load(s: AsyncSession) -> set[str]:
    return set((await s.execute(select(EmailExclusion.value))).scalars())


async def add(s: AsyncSession, value: str, reason: str, actor: str) -> None:
    stmt = insert(EmailExclusion).values(
        value=value.strip().lower(), reason=reason, created_by=actor
    )
    # An unsubscribe takes over a manual entry, so it can no longer be removed by hand.
    if reason == "unsubscribed":
        stmt = stmt.on_conflict_do_update(
            index_elements=["tenant_id", "value"], set_={"reason": reason}
        )
    else:
        stmt = stmt.on_conflict_do_nothing(index_elements=["tenant_id", "value"])
    await s.execute(stmt)
