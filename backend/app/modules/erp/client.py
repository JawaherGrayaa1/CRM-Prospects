"""Boundary to WIND ERP. The module never reads the ERP database: it talks to the ERP
through this interface (REST + events, spec §6.2). Until the ERP exposes those
endpoints, `MockErpClient` stands in, optionally seeded from a JSON file."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Literal, Protocol
from uuid import UUID

from app.modules.places.text import domain_of, normalize_name, normalize_phone


@dataclass
class ExistingCustomers:
    """Keys used to exclude companies that are already ERP customers (EF-04)."""

    domains: set[str] = field(default_factory=set)
    phones: set[str] = field(default_factory=set)
    names: set[str] = field(default_factory=set)


@dataclass
class Exchange:
    """One email of the conversation, for the contact's history in the ERP (EF-71)."""

    id: str
    direction: Literal["in", "out"]
    at: datetime
    address: str
    subject: str
    text: str
    category: str | None = None


@dataclass
class HandOver:
    """An interested prospect: company, contact and opportunity in one go (EF-70)."""

    id: UUID  # ours: the ERP updates the same opportunity when it sees it again
    company_name: str
    website: str | None
    address: str | None
    phones: list[str]
    contact_name: str
    contact_email: str
    owner: str  # the salesperson it is assigned to (EF-72)
    open: bool  # False: opened by mistake, to be closed
    history: list[Exchange]


class ErpClient(Protocol):
    simulated: bool

    async def existing_customers(self, tenant_id: UUID) -> ExistingCustomers: ...

    async def save_opportunity(self, tenant_id: UUID, given: HandOver) -> dict:
        """Creates or updates the company, the contact and the opportunity. A company the ERP
        already knows (same website domain, phone or name) is reused, never duplicated.
        Returns {"company", "contact", "opportunity", "known_company"}."""
        ...


class MockErpClient:
    simulated = True

    def __init__(self, fixture: Path | None = None):
        self._fixture = fixture

    async def existing_customers(self, tenant_id: UUID) -> ExistingCustomers:
        out = ExistingCustomers()
        if not self._fixture or not self._fixture.exists():
            return out
        data = json.loads(self._fixture.read_text(encoding="utf-8"))
        for c in data.get(str(tenant_id), data.get("*", [])):
            if d := domain_of(c.get("website") or c.get("email", "").partition("@")[2]):
                out.domains.add(d)
            if p := normalize_phone(c.get("phone")):
                out.phones.add(p[0])
            if n := normalize_name(c.get("name")):
                out.names.add(n)
        return out

    async def save_opportunity(self, tenant_id: UUID, given: HandOver) -> dict:
        """Keeps nothing: it only answers like the ERP would, always the same references for
        the same prospect."""
        known = await self.existing_customers(tenant_id)
        ref = given.id.hex[:8].upper()
        return {
            "company": f"SOC-{ref}",
            "contact": f"CON-{ref}",
            "opportunity": f"OPP-{ref}",
            "known_company": (
                domain_of(given.website) in known.domains
                or any(p in known.phones for p in given.phones)
                or normalize_name(given.company_name) in known.names
            ),
        }


def get_erp_client() -> ErpClient:
    import os

    path = os.environ.get("WP_ERP_MOCK_CUSTOMERS")
    return MockErpClient(Path(path) if path else None)
