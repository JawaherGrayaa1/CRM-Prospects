"""Boundary to WIND ERP. The module never reads the ERP database: it talks to the ERP
through this interface (REST + events, spec §6.2). Until the ERP exposes those
endpoints, `MockErpClient` stands in, optionally seeded from a JSON file."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol
from uuid import UUID

from app.modules.places.text import domain_of, normalize_name, normalize_phone


@dataclass
class ExistingCustomers:
    """Keys used to exclude companies that are already ERP customers (EF-04)."""

    domains: set[str] = field(default_factory=set)
    phones: set[str] = field(default_factory=set)
    names: set[str] = field(default_factory=set)


class ErpClient(Protocol):
    async def existing_customers(self, tenant_id: UUID) -> ExistingCustomers: ...


class MockErpClient:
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


def get_erp_client() -> ErpClient:
    import os

    path = os.environ.get("WP_ERP_MOCK_CUSTOMERS")
    return MockErpClient(Path(path) if path else None)
