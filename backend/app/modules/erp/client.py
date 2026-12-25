"""Boundary to WIND ERP. The module never reads the ERP database: it talks to the ERP
through this interface (REST + events, spec §6.2). `RestErpClient` reads the real client list.
The ERP has no endpoint for opportunities yet, so that part stays simulated; without an ERP
address, `MockErpClient` stands in for everything, optionally seeded from a JSON file."""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Literal, Protocol
from uuid import UUID

import httpx
from sqlalchemy import select

from app.core.config import Settings, get_settings
from app.core.db import tenant_session
from app.core.logging import get_logger
from app.models import Tenant
from app.modules.places.text import domain_of, normalize_name, normalize_phone

log = get_logger(__name__)


class ErpError(Exception):
    """The client list could not be read in full. A search must not go on without it, or it
    would offer existing clients as prospects."""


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

    async def existing_customers(self, tenant_id: UUID, former: bool = True) -> ExistingCustomers:
        """`former`: count inactive clients too."""
        ...

    async def former_clients(self, tenant_id: UUID) -> list[dict] | None:
        """Inactive clients as the ERP gives them; None when no real ERP is connected."""
        ...

    async def save_opportunity(self, tenant_id: UUID, given: HandOver) -> dict:
        """Creates or updates the company, the contact and the opportunity. A company the ERP
        already knows (same website domain, phone or name) is reused, never duplicated.
        Returns {"company", "contact", "opportunity", "known_company"}."""
        ...


class MockErpClient:
    simulated = True

    def __init__(self, fixture: Path | None = None):
        self._fixture = fixture

    async def former_clients(self, tenant_id: UUID) -> list[dict] | None:
        return None

    async def existing_customers(self, tenant_id: UUID, former: bool = True) -> ExistingCustomers:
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


_cache: dict[tuple[str, str | None], tuple[float, list[dict]]] = {}


class RestErpClient(MockErpClient):
    """Existing clients come from the ERP; the hand-over of opportunities is still the mock's."""

    def __init__(self, settings: Settings):
        super().__init__()
        self._s = settings

    async def former_clients(self, tenant_id: UUID) -> list[dict] | None:
        return [c for c in await self._clients(tenant_id) if is_former(c)]

    async def existing_customers(self, tenant_id: UUID, former: bool = True) -> ExistingCustomers:
        clients = await self._clients(tenant_id)
        return customer_keys([c for c in clients if former or not is_former(c)])

    async def _clients(self, tenant_id: UUID) -> list[dict]:
        erp_tenant = await self._erp_tenant(tenant_id)
        key = (self._s.erp_base_url, erp_tenant)
        hit = _cache.get(key)
        if hit and hit[0] > time.monotonic():
            return hit[1]
        clients = await self.fetch_clients(erp_tenant)
        log.info("erp.clients_read", clients=len(clients), erp_tenant=erp_tenant)
        _cache[key] = (time.monotonic() + self._s.erp_cache_s, clients)
        return clients

    async def _erp_tenant(self, tenant_id: UUID) -> str | None:
        """The ERP's own number for this tenant. Dev logins use free names ("demo-partner"):
        they stand for WP_ERP_DEV_TENANT_ID. None: every tenant (WP_ERP_ALL_TENANTS)."""
        if self._s.erp_all_tenants:
            return None
        async with tenant_session(tenant_id) as s:
            q = select(Tenant.erp_tenant_id).where(Tenant.id == tenant_id)
            ref = (await s.execute(q)).scalar_one() or ""
        if ref.isdecimal():
            return ref
        if self._s.dev_login_enabled and self._s.erp_dev_tenant_id:
            return self._s.erp_dev_tenant_id
        raise ErpError(f"no ERP tenant number for '{ref}' (see WP_ERP_DEV_TENANT_ID)")

    async def fetch_clients(self, erp_tenant: str | None) -> list[dict]:
        """Every client of the tenant (None: of all tenants), inactive ones included.
        The ERP answers with the clients of every tenant mixed together, and with some rows
        twice. Pages are read until one is empty, which works even if a server starts at page 1
        or repeats its last page."""
        s = self._s
        headers = {"Accept": "application/json"}
        if s.erp_token and (token := s.erp_token.get_secret_value().strip()):
            headers["Authorization"] = f"Bearer {token.removeprefix('Bearer ')}"
        seen: set[str] = set()
        clients: list[dict] = []
        repeated = 0
        async with httpx.AsyncClient(
            base_url=s.erp_base_url.rstrip("/"), headers=headers, timeout=s.erp_timeout_s
        ) as http:
            for page in range(s.erp_max_pages):
                rows = await self._page(http, page)
                if not rows:
                    break
                before = len(seen)
                for row in rows:
                    kind = str(row.get("type") or "")
                    c = row.get("client") if isinstance(row.get("client"), dict) else {}
                    seen_as = c.get("uuid") or c.get("id") or json.dumps(row, sort_keys=True)
                    if (ref := f"{kind}:{seen_as}") in seen:
                        continue
                    seen.add(ref)
                    owner = row.get("tenantId") or c.get("tenantId")
                    if kind == "CLIENT" and c and erp_tenant in (None, str(owner)):
                        clients.append(c)
                repeated = repeated + 1 if len(seen) == before else 0
                if repeated == 2:
                    break
            else:
                raise ErpError(f"more than {s.erp_max_pages} pages (see WP_ERP_MAX_PAGES)")
        if seen and not clients:
            raise ErpError(f"the ERP answered, but with no client of tenant {erp_tenant or 'any'}")
        return clients

    async def _page(self, http: httpx.AsyncClient, page: int) -> list[dict]:
        params = {"pageIndex": page, "pageSize": self._s.erp_page_size}
        try:
            r = await http.get("/api/wind-crm/tiers/contacts", params=params)
        except httpx.HTTPError as e:
            raise ErpError(f"page {page}: no answer ({type(e).__name__})") from e
        # Redirects are not followed: they lead to a login page.
        if r.status_code in (401, 403) or r.is_redirect:
            raise ErpError(f"access refused (HTTP {r.status_code}): check WP_ERP_TOKEN")
        if r.status_code != 200:
            raise ErpError(f"page {page}: HTTP {r.status_code}")
        try:
            rows = r.json()["content"]
        except (ValueError, KeyError, TypeError) as e:
            raise ErpError(f"page {page}: unexpected answer") from e
        if not isinstance(rows, list) or not all(isinstance(x, dict) for x in rows):
            raise ErpError(f"page {page}: unexpected answer")
        return rows


def is_former(client: dict) -> bool:
    return client.get("state") == "INACTIVE"


def phones_of(client: dict) -> list[str]:
    """Of the client and its addresses. Typed by hand: a field may hold several numbers."""
    fields = [client.get("phone")]
    for a in client.get("tiers_address") or []:
        fields += [a.get("mobile"), a.get("profPhone")]
    found = (normalize_phone(p) for f in fields if f for p in re.split(r"[/;,]", f))
    return list(dict.fromkeys(p[0] for p in found if p))


def customer_keys(clients: list[dict]) -> ExistingCustomers:
    """What identifies the clients. "web" may hold any word: what is not usable is left out."""
    out = ExistingCustomers()
    for c in clients:
        emails = [c.get("email"), *(a.get("email") for a in c.get("tiers_address") or [])]
        for site in (c.get("web"), *((e or "").partition("@")[2] for e in emails)):
            if d := domain_of(site):
                out.domains.add(d)
        out.phones.update(phones_of(c))
        for name in (c.get("name"), c.get("alternative_Name")):
            if n := normalize_name(name):
                out.names.add(n)
    return out


def get_erp_client() -> ErpClient:
    import os

    settings = get_settings()
    if settings.erp_base_url:
        return RestErpClient(settings)

    path = os.environ.get("WP_ERP_MOCK_CUSTOMERS")
    return MockErpClient(Path(path) if path else None)
