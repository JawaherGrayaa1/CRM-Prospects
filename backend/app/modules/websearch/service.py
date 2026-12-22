"""Live web search: queries -> company websites -> candidate companies.

Runs next to the database search and holds no transaction during network I/O. Only the
site's own pages are used for facts and contacts; the engine's titles and snippets just
tell us where to look. A failing engine never fails the lead list: the outcome is
reported in the list's stats instead.
"""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import func, select

from app.core.config import Settings
from app.core.db import tenant_session
from app.core.logging import get_logger
from app.models import Company, Place
from app.modules.enrichment.website_reader import SiteResult, WebsiteReader
from app.modules.places.geo import GOVERNORATES
from app.modules.places.text import domain_of, normalize_name, normalize_text
from app.modules.sourcing.base import CandidateRecord
from app.modules.websearch.assess import (
    SiteFacts,
    assess,
    company_name,
    is_company_domain,
    looks_like_listing,
)
from app.modules.websearch.providers import WebSearchError, WebSearchProvider
from app.modules.websearch.queries import build_queries

log = get_logger(__name__)

SOURCE = "web"
_MAX_CONSECUTIVE_FAILURES = 3
# Phones used to match a site with a database record. A long list is a branch directory,
# and matching on all of it would merge separate branches into one company.
_MAX_MATCH_PHONES = 3

Progress = Callable[..., Awaitable[None]]


@dataclass
class WebSearchOutcome:
    records: list[CandidateRecord] = field(default_factory=list)
    sites: dict[str, SiteResult] = field(default_factory=dict)  # read now, by domain
    stats: dict = field(default_factory=dict)
    queries_sent: int = 0


async def find_sites(
    provider: WebSearchProvider, queries: list[str], max_sites: int, progress: Progress
) -> tuple[dict[str, str], dict]:
    """Returns {domain: homepage URL}, best-ranked first, and the search stats."""
    sites: dict[str, str] = {}
    ranked: list[tuple[int, int, str, str]] = []
    listings: set[str] = set()  # one listing page is enough to rule a domain out
    results = sent = failures = in_a_row = 0
    error: str | None = None
    try:
        for i, q in enumerate(queries):
            if i:
                await asyncio.sleep(provider.delay_s)
            sent += 1
            try:
                hits = await provider.search(q)
                in_a_row = 0
            except WebSearchError as e:
                failures, in_a_row, error = failures + 1, in_a_row + 1, str(e)
                log.warning("web_search.query_failed", error=error)
                if e.fatal or in_a_row >= _MAX_CONSECUTIVE_FAILURES:
                    break
                continue
            results += len(hits)
            for rank, h in enumerate(hits):
                dom = domain_of(h.url)
                if dom and looks_like_listing(h.title):
                    listings.add(dom)
                if dom and is_company_domain(dom):
                    scheme, _, rest = h.url.partition("://")
                    ranked.append((rank, i, dom, f"{scheme}://{rest.split('/')[0]}/"))
            await progress(stage="search", web_queries=sent, web_total=len(queries))
    finally:
        await provider.aclose()
    # Round-robin over the queries, so the site cap does not favour the first ones.
    for _, _, dom, url in sorted(ranked):
        if len(sites) >= max_sites:
            break
        if dom not in listings:
            sites.setdefault(dom, url)
    complete = failures == 0 and sent == len(queries)
    status = "ok" if complete else "partial" if failures < sent else "failed"
    stats = {"status": status, "queries": sent, "results": results, "sites": len(sites)}
    return sites, stats | ({"error": error} if error else {})


async def _known_companies(
    tenant_id: UUID, domains: list[str], ttl: timedelta
) -> dict[str, Company]:
    """Companies whose site this tenant already read recently: no need to read it again."""
    async with tenant_session(tenant_id) as s:
        rows = await s.execute(
            select(Company).where(
                Company.domain.in_(domains),
                Company.enriched_at > datetime.now(UTC) - ttl,
                Company.website_summary.is_not(None),
            )
        )
        return {c.domain: c for c in rows.scalars()}


async def locality_index(tenant_id: UUID) -> dict[str, str]:
    """Town name -> governorate, learnt from the reference places. Only names that
    clearly belong to one governorate ("hammamet" -> Nabeul)."""
    async with tenant_session(tenant_id) as s:
        rows = (
            await s.execute(
                select(Place.locality, Place.governorate_code, func.count())
                .where(Place.locality.is_not(None), Place.governorate_code.is_not(None))
                .group_by(Place.locality, Place.governorate_code)
            )
        ).all()
    counts: dict[str, Counter[str]] = {}
    for name, code, n in rows:
        key = normalize_text(name)
        if len(key) >= 4 and key not in ("tunisie", "tunisia", "تونس"):
            counts.setdefault(key, Counter())[code] += n
    out = {}
    for key, c in counts.items():
        code, n = c.most_common(1)[0]
        if n >= 5 and n >= 0.9 * c.total():
            out[key] = code
    return out


def _facts(domain: str, r: SiteResult) -> SiteFacts:
    return SiteFacts(
        domain=domain,
        title=r.title or "",
        summary=r.summary or "",
        text=r.text,
        addresses=tuple(r.addresses),
        site_name=r.site_name,
        phone_count=len(r.phones),
    )


async def search_web(
    tenant_id: UUID,
    icp: dict,
    provider: WebSearchProvider | None,
    reader_factory: Callable[[], WebsiteReader],
    settings: Settings,
    known_ttl: timedelta,
    progress: Progress,
) -> WebSearchOutcome:
    out = WebSearchOutcome()
    if provider is None:
        out.stats = {"status": "not_configured"}
        return out
    queries, wanted = build_queries(icp, settings.web_search_max_queries)
    if not queries:
        await provider.aclose()
        out.stats = {"status": "no_criteria"}
        return out
    urls, out.stats = await find_sites(
        provider, queries, settings.web_search_max_sites_per_list, progress
    )
    out.queries_sent = out.stats["queries"]
    out.stats |= {"provider": provider.name, "queries_to_cover_all": wanted}
    if not urls:
        return out

    known = await _known_companies(tenant_id, list(urls), known_ttl)
    to_read = {d: u for d, u in urls.items() if d not in known}
    if to_read and settings.crawler_enabled:
        reader = reader_factory()
        sem = asyncio.Semaphore(settings.crawler_concurrency)
        done = 0

        async def read(domain: str, url: str) -> None:
            nonlocal done
            async with sem:
                out.sites[domain] = await reader.read(url)
            done += 1
            if done % 5 == 0:
                await progress(stage="web_read", enriched=done, to_enrich=len(to_read))

        await progress(stage="web_read", enriched=0, to_enrich=len(to_read))
        try:
            await asyncio.gather(*(read(d, u) for d, u in to_read.items()))
        finally:
            await reader.aclose()

    localities = await locality_index(tenant_id)
    dropped: Counter[str] = Counter()
    for domain, url in urls.items():
        if domain in known:
            c = known[domain]
            site = SiteFacts(
                domain,
                title=c.name,
                summary=c.website_summary or "",
                site_name=c.name,
                governorate_code=c.governorate_code,
            )
            phones: list[str] = []
        else:
            r = out.sites.get(domain)
            if r is None or not r.ok:
                dropped["blocked_by_robots" if r and r.blocked_by_robots else "unreadable"] += 1
                continue
            site = _facts(domain, r)
            phones = [p.value for p in r.phones][:_MAX_MATCH_PHONES]
        v = assess(icp, site, localities)
        if not v.keep:
            dropped[v.reason] += 1
            continue
        name = company_name(site)
        out.records.append(
            CandidateRecord(
                source=SOURCE,
                source_id=domain,
                name=name,
                name_norm=normalize_name(name),
                lat=None,
                lon=None,
                sectors=v.sectors,
                governorate_code=v.governorate_code,
                locality=v.locality
                or (GOVERNORATES[v.governorate_code][0] if v.governorate_code else None),
                address=site.addresses[0] if site.addresses else None,
                domain=domain,
                websites=[url],
                phones=phones,
            )
        )
    kept = {r.source_id for r in out.records}
    out.sites = {d: r for d, r in out.sites.items() if d in kept}
    out.stats |= {
        "sites_read": len(to_read) if settings.crawler_enabled else 0,
        "companies": len(kept),
        "dropped": dict(dropped),
        "emails": sum(len(r.emails) for r in out.sites.values()),
        "phones": sum(len(r.phones) for r in out.sites.values()),
    }
    return out
