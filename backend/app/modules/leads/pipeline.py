"""Build a ranked lead list from an ICP.

Stages (each in its own short transaction so progress is visible and no transaction is
held open across network I/O):

  1. search     every enabled connector returns candidate records for the ICP; at the
                same time, the live web search finds and reads company websites
  2. resolve    records are merged across sources, ERP customers and exclusions removed,
                companies and contact points upserted with provenance
  3. enrich     for the best candidates with a website, read public contact pages
  4. score      deterministic rules for all; AI fit score for the top N if configured
  5. publish    leads are written ranked, stats saved, outbox event emitted

The pipeline is idempotent per list: a retry deletes the list's leads and re-runs, and
companies/contact points are upserts.
"""

from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import delete, exists, func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.db import tenant_session
from app.core.logging import get_logger
from app.models import Company, ContactPoint, DomainEvent, Lead, LeadList, Place, UsageEvent
from app.modules.enrichment.website_reader import SiteResult, WebsiteReader
from app.modules.erp.client import ErpClient, ExistingCustomers, get_erp_client
from app.modules.jobs import queue
from app.modules.places.geo import GOVERNORATES
from app.modules.places.sectors import SECTORS
from app.modules.places.text import classify_email, domain_of, normalize_text
from app.modules.scoring import rules
from app.modules.scoring.ai import PROMPT_VERSION, ai_score, combine
from app.modules.scoring.llm import LLMError, LLMNotConfigured, LLMProvider, get_provider
from app.modules.sourcing.base import CandidateRecord, SearchQuery
from app.modules.sourcing.erp_clients import candidates as erp_candidates
from app.modules.sourcing.merge import MergedCompany, merge_records
from app.modules.sourcing.registry import (
    ERP_SOURCE,
    LIVE_SOURCES,
    WEB_SOURCE,
    WEBSITE_RELIABILITY,
    get_connector,
)
from app.modules.websearch.providers import WebSearchProvider, get_web_search
from app.modules.websearch.service import WebSearchOutcome, search_web

log = get_logger(__name__)

# Credit cost per billable action (spec §3.2). Local reference data costs nothing.
CREDIT_COSTS = {"search": 0, "website_read": 1, "ai_score": 1, "ai_draft": 1, "web_search": 1}
ENRICH_TTL = timedelta(days=30)
SOURCE_RELIABILITY = {
    "overture": 0.65,
    "annupro": 0.6,
    "osm": 0.55,
    "website": WEBSITE_RELIABILITY,
    "web": 0.6,
    "erp": 0.8,
}


class ListCancelled(Exception):
    pass


@dataclass
class Deps:
    settings: Settings = field(default_factory=get_settings)
    erp: ErpClient = field(default_factory=get_erp_client)
    llm: LLMProvider | None = None
    reader_factory: Any = None  # () -> WebsiteReader
    web_search: WebSearchProvider | None = None

    def provider(self) -> LLMProvider:
        return self.llm or get_provider(self.settings)

    def reader(self) -> WebsiteReader:
        return self.reader_factory() if self.reader_factory else WebsiteReader()

    def search_engine(self) -> WebSearchProvider | None:
        return self.web_search or get_web_search(self.settings)


# ----------------------------------------------------------------------------- helpers
def query_from_icp(icp: dict) -> SearchQuery:
    return SearchQuery(
        sectors=tuple(icp.get("sectors") or ()),
        categories=tuple(icp.get("categories") or ()),
        governorates=tuple(icp.get("governorates") or ()),
        keywords=tuple(icp.get("keywords") or ()),
        exclude_keywords=tuple(icp.get("exclude_keywords") or ()),
    )


def criteria_from_icp(icp: dict) -> rules.IcpCriteria:
    return rules.IcpCriteria(
        sectors=frozenset(icp.get("sectors") or ()),
        categories=frozenset(icp.get("categories") or ()),
        governorates=frozenset(icp.get("governorates") or ()),
        localities=tuple(icp.get("localities") or ()),
        keywords=tuple(icp.get("keywords") or ()),
        weights=rules.normalize_weights(icp.get("weights")),
    )


def contact_label(kind: str, value: str, domain: str | None, hint: str | None = None) -> str | None:
    if kind == "email":
        return classify_email(value, domain)
    if kind == "phone":
        return hint if hint in ("mobile", "fixed", "other") else None
    return None


def contact_confidence(kind: str, label: str | None, provenance: list[dict]) -> int:
    """EF-SRC-12: confidence grows with source reliability and cross-source agreement."""
    sources = {p.get("source") for p in provenance}
    if not sources:
        return 0
    base = max(SOURCE_RELIABILITY.get(s, 0.5) for s in sources)
    base += 0.15 * (len(sources) - 1)
    if kind == "email" and label == "personal":
        base -= 0.10
    return int(round(100 * max(0.05, min(base, 0.95))))


def _phone_type(value: str) -> str | None:
    from app.modules.places.text import normalize_phone

    n = normalize_phone(value)
    return n[1] if n else None


def _is_customer(m: MergedCompany, existing: ExistingCustomers) -> bool:
    if m.domain and m.domain in existing.domains:
        return True
    if any(c.kind == "phone" and c.value in existing.phones for c in m.contacts):
        return True
    return bool(m.name_norm and m.name_norm in existing.names)


async def _check_not_cancelled(s: AsyncSession, list_id: UUID) -> None:
    status = (await s.execute(select(LeadList.status).where(LeadList.id == list_id))).scalar_one()
    if status == "cancelled":
        raise ListCancelled()


async def _progress(tenant_id: UUID, job_id: UUID | None, lock_s: int, **progress) -> None:
    if job_id is None:
        return
    async with tenant_session(tenant_id) as s:
        await queue.heartbeat(s, job_id, lock_s, progress)


def usage_event(action: str, quantity: int, ref: str, **meta) -> UsageEvent:
    return UsageEvent(
        action=action,
        quantity=quantity,
        credits=CREDIT_COSTS.get(action, 0) * quantity,
        ref=ref,
        meta=meta,
    )


# ----------------------------------------------------------------------------- stages
async def _search(
    s: AsyncSession, icp: dict, settings: Settings
) -> tuple[list[CandidateRecord], dict, list[str]]:
    """Returns candidates, the count per source, and the sources with no reference data
    loaded at all, so an empty result can say "run the places loader" instead of
    looking like "no company matches"."""
    q = query_from_icp(icp)
    records: list[CandidateRecord] = []
    per_source: dict[str, int] = {}
    not_loaded: list[str] = []
    for key in icp.get("sources") or ["overture", "osm"]:
        if key in LIVE_SOURCES:
            continue  # read at run time, see build_lead_list
        conn = get_connector(key)
        found = await conn.search(s, q, settings.max_candidates_per_search)
        per_source[key] = len(found)
        records.extend(found)
        if not found and not await _source_has_places(s, key):
            not_loaded.append(key)
    return records, per_source, not_loaded


async def _search_live(
    deps: Deps, tenant_id: UUID, icp: dict, job_id: UUID | None
) -> WebSearchOutcome | None:
    """The live web search, or None when the ICP does not use it. It is an addition to
    the database search, so an unexpected error is reported and never fails the list."""
    if WEB_SOURCE not in (icp.get("sources") or ()):
        return None

    async def progress(**values) -> None:
        await _progress(tenant_id, job_id, deps.settings.job_lock_timeout_s, **values)

    try:
        return await search_web(
            tenant_id,
            icp,
            deps.search_engine(),
            deps.reader,
            deps.settings,
            ENRICH_TTL,
            progress,
        )
    except Exception as e:
        log.warning("web_search.unexpected", error=repr(e))
        return WebSearchOutcome(stats={"status": "failed", "error": type(e).__name__})


async def _source_has_places(s: AsyncSession, source: str) -> bool:
    return bool((await s.execute(select(exists().where(Place.source == source)))).scalar_one())


async def _upsert_companies(s: AsyncSession, merged: list[MergedCompany]) -> dict[int, UUID]:
    """Returns index-in-merged -> company id. Reuses a tenant's existing company by
    dedupe key or domain so enrichment is shared across lists."""
    keys = [m.dedupe_key() for m in merged]
    domains = [m.domain for m in merged if m.domain]
    existing = (
        await s.execute(
            select(Company.id, Company.dedupe_key, Company.domain).where(
                (Company.dedupe_key.in_(keys)) | (Company.domain.in_(domains or [""]))
            )
        )
    ).all()
    by_key = {r.dedupe_key: r.id for r in existing}
    by_domain = {r.domain: r.id for r in existing if r.domain}

    ids: dict[int, UUID] = {}
    to_insert: list[tuple[int, dict]] = []
    seen_keys: dict[str, int] = {}
    for i, m in enumerate(merged):
        cid = by_key.get(keys[i]) or (by_domain.get(m.domain) if m.domain else None)
        if cid:
            ids[i] = cid
            continue
        if keys[i] in seen_keys:  # two merged groups mapping to one key in this batch
            continue
        seen_keys[keys[i]] = i
        to_insert.append(
            (
                i,
                {
                    "dedupe_key": keys[i],
                    "name": m.name,
                    "name_norm": m.name_norm,
                    "domain": m.domain,
                    "category": m.category,
                    "sectors": m.sectors,
                    "governorate_code": m.governorate_code,
                    "locality": m.locality or m.delegation,
                    "address": m.address,
                    "lat": m.lat,
                    "lon": m.lon,
                    "source_refs": [
                        {"source": r.source, "source_id": r.source_id} for r in m.records
                    ],
                },
            )
        )
    for start in range(0, len(to_insert), 500):
        chunk = to_insert[start : start + 500]
        stmt = insert(Company).values([v for _, v in chunk])
        stmt = stmt.on_conflict_do_update(
            index_elements=[Company.tenant_id, Company.dedupe_key],
            set_={"updated_at": func.now()},
        ).returning(Company.id, Company.dedupe_key)
        for row in (await s.execute(stmt)).all():
            ids[seen_keys[row.dedupe_key]] = row.id
    for i in range(len(merged)):
        if i not in ids:
            ids[i] = ids[seen_keys[keys[i]]]
    # Reused companies: append any new source references (provenance of the company).
    reused = {r.id for r in existing}
    for i, m in enumerate(merged):
        if ids[i] not in reused:
            continue
        refs = [{"source": r.source, "source_id": r.source_id} for r in m.records]
        await s.execute(
            text(
                "UPDATE companies SET source_refs = (SELECT coalesce(jsonb_agg(DISTINCT e), "
                "'[]'::jsonb) FROM jsonb_array_elements(source_refs || CAST(:refs AS jsonb)) e), "
                "sectors = ARRAY(SELECT DISTINCT unnest(sectors || CAST(:sectors AS text[]))), "
                "governorate_code = coalesce(governorate_code, :gov) "
                "WHERE id = :id"
            ),
            {
                "refs": json.dumps(refs),
                "sectors": m.sectors,
                "gov": m.governorate_code,
                "id": ids[i],
            },
        )
    return ids


async def _upsert_contacts(s: AsyncSession, rows: list[dict]) -> None:
    if not rows:
        return
    # Merge rows hitting the same (company, kind, value) in one statement.
    merged: dict[tuple, dict] = {}
    for r in rows:
        k = (r["company_id"], r["kind"], r["value"])
        if k in merged:
            for p in r["provenance"]:
                if p not in merged[k]["provenance"]:
                    merged[k]["provenance"].append(p)
            merged[k]["label"] = merged[k]["label"] or r.get("label")
        else:
            merged[k] = {**r, "provenance": list(r["provenance"])}
    values = list(merged.values())
    for start in range(0, len(values), 500):
        stmt = insert(ContactPoint).values(values[start : start + 500])
        stmt = stmt.on_conflict_do_update(
            index_elements=[ContactPoint.company_id, ContactPoint.kind, ContactPoint.value],
            set_={
                "provenance": text(
                    "(SELECT jsonb_agg(DISTINCT e) FROM jsonb_array_elements("
                    "contact_points.provenance || EXCLUDED.provenance) e)"
                ),
                "label": func.coalesce(ContactPoint.label, stmt.excluded.label),
                "last_seen": func.now(),
            },
        )
        await s.execute(stmt)


def _source_contacts(company_id: UUID, m: MergedCompany, now: str) -> list[dict]:
    out = []
    for c in m.contacts:
        # Emails and phones of the web search are saved with the page they were read on
        # (see website_contacts), which is better provenance than "found on the web".
        refs = [r for r in c.sources if c.kind == "website" or r["source"] != WEB_SOURCE]
        if not refs:
            continue
        prov = [{**ref, "collected_at": now} for ref in refs]
        hint = _phone_type(c.value) if c.kind == "phone" else None
        out.append(
            {
                "company_id": company_id,
                "kind": c.kind,
                "value": c.value,
                "label": contact_label(c.kind, c.value, m.domain, hint),
                "provenance": prov,
            }
        )
    return out


async def read_websites(
    deps: Deps,
    targets: list[tuple[UUID, str, str | None]],
    tenant_id: UUID,
    job_id: UUID | None,
) -> tuple[list[dict], dict[UUID, SiteResult]]:
    """Read websites concurrently (no DB transaction held). Returns contact rows + results."""
    s = deps.settings
    sem = asyncio.Semaphore(s.crawler_concurrency)
    reader = deps.reader()
    results: dict[UUID, SiteResult] = {}
    done = 0

    async def one(cid: UUID, url: str) -> None:
        nonlocal done
        async with sem:
            results[cid] = await reader.read(url)
        done += 1
        if done % 10 == 0:
            await _progress(
                tenant_id,
                job_id,
                s.job_lock_timeout_s,
                stage="enrich",
                enriched=done,
                to_enrich=len(targets),
            )

    try:
        await asyncio.gather(*(one(cid, url) for cid, url, _ in targets))
    finally:
        await reader.aclose()

    return website_contacts(results, {cid: dom for cid, _, dom in targets}), results


def website_contacts(
    results: dict[UUID, SiteResult], domains: dict[UUID, str | None]
) -> list[dict]:
    """Contact rows for what was read on each company's site, with the page as provenance."""
    now = datetime.now(UTC).isoformat()
    rows: list[dict] = []
    for cid, res in results.items():
        for f in res.emails:
            dom = domains.get(cid)
            rows.append(
                {
                    "company_id": cid,
                    "kind": "email",
                    "value": f.value,
                    "label": classify_email(f.value, dom),
                    "provenance": [{"source": "website", "url": f.url, "collected_at": now}],
                }
            )
        for f in res.phones:
            rows.append(
                {
                    "company_id": cid,
                    "kind": "phone",
                    "value": f.value,
                    "label": f.label,
                    "provenance": [{"source": "website", "url": f.url, "collected_at": now}],
                }
            )
    return rows


async def save_website_results(
    s: AsyncSession, contact_rows: list[dict], results: dict[UUID, SiteResult], usage_ref: str
) -> int:
    """Stores what read_websites() found and records the usage. Returns the sites read OK."""
    await _upsert_contacts(s, contact_rows)
    for cid, res in results.items():
        await s.execute(
            update(Company)
            .where(Company.id == cid)
            .values(
                enriched_at=func.now(),
                website_summary=res.summary if res.ok else Company.website_summary,
            )
        )
    ok = sum(1 for r in results.values() if r.ok)
    s.add(usage_event("website_read", len(results), usage_ref, ok=ok))
    return ok


def refresh_confidence(cps: list[ContactPoint]) -> None:
    """Recompute contact confidence from the merged provenance (EF-SRC-12)."""
    for cp in cps:
        conf = contact_confidence(cp.kind, cp.label, cp.provenance or [])
        if conf != cp.confidence:
            cp.confidence = conf


@dataclass
class Scored:
    company_id: UUID
    rule: rules.RuleScore
    features: rules.CompanyFeatures
    company: dict
    ai: int | None = None
    ai_reason: str | None = None
    ai_status: str = "skipped"

    @property
    def final(self) -> int:
        return combine(self.rule.score, self.ai)


async def _load_features(s: AsyncSession, company_ids: list[UUID]) -> tuple[dict, dict]:
    comps = {
        c.id: c
        for c in (await s.execute(select(Company).where(Company.id.in_(company_ids)))).scalars()
    }
    contacts: dict[UUID, list[ContactPoint]] = defaultdict(list)
    for cp in (
        await s.execute(select(ContactPoint).where(ContactPoint.company_id.in_(company_ids)))
    ).scalars():
        contacts[cp.company_id].append(cp)
    return comps, contacts


def _features(
    c: Company, cps: list[ContactPoint], source_conf: float | None
) -> rules.CompanyFeatures:
    usable_emails = [cp for cp in cps if cp.kind == "email" and cp.verification != "invalid"]
    phones = [cp for cp in cps if cp.kind == "phone"]
    sources = {r.get("source") for r in (c.source_refs or [])}
    sources |= {p.get("source") for cp in cps for p in (cp.provenance or [])}
    if "website" in sources:
        sources.discard(WEB_SOURCE)  # the same site, found then read: one source, not two
    return rules.CompanyFeatures(
        name_norm=c.name_norm,
        category=c.category,
        sectors=frozenset(c.sectors or ()),
        governorate_code=c.governorate_code,
        locality_text=normalize_text(" ".join(filter(None, [c.locality, c.address]))),
        email_labels=tuple(cp.label or "nominative" for cp in usable_emails),
        phone_labels=tuple(cp.label or "other" for cp in phones),
        has_website=any(cp.kind == "website" for cp in cps) or bool(c.domain),
        has_social=any(cp.kind == "social" for cp in cps),
        sources=frozenset(s for s in sources if s),
        best_source_confidence=source_conf,
        website_text=normalize_text(c.website_summary),
    )


def _icp_for_ai(icp: dict) -> dict:
    return {
        "name": icp.get("name"),
        "description": icp.get("description"),
        "sectors": [SECTORS[k].label_fr for k in icp.get("sectors") or [] if k in SECTORS],
        "categories": icp.get("categories") or [],
        "governorates": [
            GOVERNORATES[g][0] for g in icp.get("governorates") or [] if g in GOVERNORATES
        ],
        "localities": icp.get("localities") or [],
        "keywords": icp.get("keywords") or [],
    }


def _company_for_ai(c: Company, cps: list[ContactPoint]) -> dict:
    return {
        "name": c.name,
        "category": c.category,
        "sectors": c.sectors,
        "governorate": GOVERNORATES.get(c.governorate_code or "", ("",))[0],
        "locality": c.locality,
        "address": c.address,
        "website": c.domain,
        "has_email": any(cp.kind == "email" for cp in cps),
        "has_phone": any(cp.kind == "phone" for cp in cps),
        "website_text": (c.website_summary or "")[:1500],
    }


# ----------------------------------------------------------------------------- entry
async def build_lead_list(
    tenant_id: UUID, list_id: UUID, job_id: UUID | None = None, deps: Deps | None = None
) -> dict:
    deps = deps or Deps()
    st = deps.settings
    lock_s = st.job_lock_timeout_s
    stats: dict[str, Any] = {}

    # 1. start + search + resolve ------------------------------------------------
    async with tenant_session(tenant_id) as s:
        ll = (await s.execute(select(LeadList).where(LeadList.id == list_id))).scalar_one()
        if ll.status == "cancelled":
            return {"cancelled": True}
        icp = dict(ll.icp_snapshot)
        await s.execute(delete(Lead).where(Lead.list_id == list_id))  # idempotent retry
        await s.execute(
            update(LeadList)
            .where(LeadList.id == list_id)
            .values(status="running", started_at=func.now(), error=None)
        )
    await _progress(tenant_id, job_id, lock_s, stage="erp_clients")
    # The other sources never return a client. With the ERP as a source, clients are wanted.
    want_clients = ERP_SOURCE in (icp.get("sources") or ())
    existing = await deps.erp.existing_customers(tenant_id)
    clients = await deps.erp.clients(tenant_id) if want_clients else None
    await _progress(tenant_id, job_id, lock_s, stage="search")

    async def search_database():
        async with tenant_session(tenant_id) as s:
            return await _search(s, icp, st)

    # Side by side: the web search spends its time waiting for the network.
    (records, per_source, not_loaded), web = await asyncio.gather(
        search_database(), _search_live(deps, tenant_id, icp, job_id)
    )
    if web is not None:
        records = records + web.records
        per_source[WEB_SOURCE] = len(web.records)
        stats["web_search"] = web.stats
    if clients is not None:
        from_erp, unknown = erp_candidates(clients, query_from_icp(icp), records)
        records = records + from_erp
        per_source[ERP_SOURCE] = len(from_erp)
        stats["erp_clients_not_matched"] = unknown
    elif want_clients:
        not_loaded.append(ERP_SOURCE)
    async with tenant_session(tenant_id) as s:
        if not_loaded:
            stats["sources_not_loaded"] = not_loaded
            log.warning("search.sources_not_loaded", list_id=str(list_id), sources=not_loaded)
        merged = merge_records(records)
        stats |= {
            "candidates_by_source": per_source,
            "candidates": len(records),
            "merged_companies": len(merged),
        }
        before = len(merged)
        merged = [m for m in merged if ERP_SOURCE in m.sources or not _is_customer(m, existing)]
        stats["excluded_existing_customers"] = before - len(merged)
        if icp.get("require_contact"):
            before = len(merged)
            merged = [
                m
                for m in merged
                if any(c.kind in ("email", "phone") for c in m.contacts) or m.domain
            ]
            stats["excluded_no_contact"] = before - len(merged)
        ids = await _upsert_companies(s, merged)
        now = datetime.now(UTC).isoformat()
        rows = [r for i, m in enumerate(merged) for r in _source_contacts(ids[i], m, now)]
        await _upsert_contacts(s, rows)
        s.add(usage_event("search", 1, f"lead_list:{list_id}", candidates=len(records)))
        if web is not None:
            stats["web_only_companies"] = sum(m.sources == {WEB_SOURCE} for m in merged)
            if web.queries_sent:
                s.add(
                    usage_event(
                        "web_search",
                        web.queries_sent,
                        f"lead_list:{list_id}",
                        provider=web.stats.get("provider"),
                    )
                )
            read = {
                ids[i]: (web.sites[r.source_id], m.domain)
                for i, m in enumerate(merged)
                for r in m.records
                if r.source == WEB_SOURCE and r.source_id in web.sites
            }
            if read:
                results = {cid: site for cid, (site, _) in read.items()}
                crow = website_contacts(results, {cid: dom for cid, (_, dom) in read.items()})
                await save_website_results(s, crow, results, f"lead_list:{list_id}")
        await _check_not_cancelled(s, list_id)
    company_ids = list(dict.fromkeys(ids[i] for i in range(len(merged))))
    client_ids = {ids[i] for i, m in enumerate(merged) if ERP_SOURCE in m.sources}
    source_conf = {}
    for i, m in enumerate(merged):
        source_conf[ids[i]] = (
            max(source_conf.get(ids[i]) or 0, m.best_source_confidence or 0) or None
        )
    await _progress(tenant_id, job_id, lock_s, stage="pre_score", companies=len(company_ids))

    # 2. pre-score to pick who is worth enriching -----------------------------------
    crit = criteria_from_icp(icp)
    async with tenant_session(tenant_id) as s:
        comps, contacts = await _load_features(s, company_ids)
    pre = sorted(
        company_ids,
        key=lambda cid: (
            rules.score(crit, _features(comps[cid], contacts[cid], source_conf.get(cid))).score
        ),
        reverse=True,
    )
    fresh_cutoff = datetime.now(UTC) - ENRICH_TTL
    targets = []
    if st.crawler_enabled:
        for cid in pre:
            c = comps[cid]
            has_email = any(cp.kind == "email" for cp in contacts[cid])
            site = next(
                (cp.value for cp in contacts[cid] if cp.kind == "website" and domain_of(cp.value)),
                None,
            )
            if site and not has_email and not (c.enriched_at and c.enriched_at > fresh_cutoff):
                targets.append((cid, site, c.domain))
            if len(targets) >= st.crawler_max_sites_per_list:
                break
    stats["websites_to_read"] = len(targets)

    # 3. enrich (network, no transaction) --------------------------------------------
    if targets:
        await _progress(
            tenant_id, job_id, lock_s, stage="enrich", enriched=0, to_enrich=len(targets)
        )
        crow, results = await read_websites(deps, targets, tenant_id, job_id)
        async with tenant_session(tenant_id) as s:
            ok = await save_website_results(s, crow, results, f"lead_list:{list_id}")
            await _check_not_cancelled(s, list_id)
        stats |= {
            "websites_read_ok": ok,
            "websites_blocked_by_robots": sum(r.blocked_by_robots for r in results.values()),
            "websites_rendered_with_js": sum(bool(r.rendered_pages) for r in results.values()),
            "emails_found_on_websites": sum(len(r.emails) for r in results.values()),
            "phones_found_on_websites": sum(len(r.phones) for r in results.values()),
        }

    # 4. score --------------------------------------------------------------------
    async with tenant_session(tenant_id) as s:
        comps, contacts = await _load_features(s, company_ids)
        for cps in contacts.values():
            refresh_confidence(cps)
    scored = []
    for cid in company_ids:
        f = _features(comps[cid], contacts[cid], source_conf.get(cid))
        scored.append(
            Scored(cid, rules.score(crit, f), f, _company_for_ai(comps[cid], contacts[cid]))
        )
    scored.sort(key=lambda x: x.rule.score, reverse=True)

    provider = deps.provider()
    ai_targets = scored[: min(st.llm_max_leads_per_list, ll.max_leads)]
    if ai_targets and provider.name != "none":
        await _progress(
            tenant_id, job_id, lock_s, stage="ai_score", ai_done=0, ai_total=len(ai_targets)
        )
        sem = asyncio.Semaphore(4)
        icp_ai = _icp_for_ai(icp)
        usage_rows: list[UsageEvent] = []

        async def run_ai(sc: Scored) -> None:
            async with sem:
                try:
                    r = await ai_score(provider, icp_ai, sc.company)
                    sc.ai, sc.ai_reason, sc.ai_status = r.score, r.reason, "ok"
                    usage_rows.append(
                        usage_event(
                            "ai_score",
                            1,
                            f"company:{sc.company_id}",
                            model=r.model,
                            prompt=PROMPT_VERSION,
                            input_tokens=r.input_tokens,
                            output_tokens=r.output_tokens,
                        )
                    )
                except (LLMError, LLMNotConfigured) as e:
                    sc.ai_status = f"error: {str(e)[:120]}"
                except Exception as e:  # never fail a list because of one AI call
                    sc.ai_status = f"error: {type(e).__name__}"

        await asyncio.gather(*(run_ai(sc) for sc in ai_targets))
        stats["ai_scored"] = sum(1 for sc in ai_targets if sc.ai_status == "ok")
        stats["ai_errors"] = sum(1 for sc in ai_targets if sc.ai_status.startswith("error"))
    else:
        stats["ai_scored"] = 0
        stats["ai_status"] = "not_configured" if provider.name == "none" else "skipped"

    # 5. rank + publish ------------------------------------------------------------
    min_score = int(icp.get("min_score") or 0)
    ranked = sorted(
        (sc for sc in scored if sc.final >= min_score),
        key=lambda x: (x.final, x.rule.components["contactability"], x.company["name"] or ""),
        reverse=True,
    )
    # The size limit is for companies found outside: the user's own clients all stay.
    outside = [sc.company_id for sc in ranked if sc.company_id not in client_ids]
    kept = client_ids.union(outside[: ll.max_leads])
    ranked = [sc for sc in ranked if sc.company_id in kept]
    async with tenant_session(tenant_id) as s:
        await _check_not_cancelled(s, list_id)
        for start in range(0, len(ranked), 500):
            await s.execute(
                insert(Lead).values(
                    [
                        {
                            "list_id": list_id,
                            "company_id": sc.company_id,
                            "rank": i + 1,
                            "score": sc.final,
                            "rule_score": sc.rule.score,
                            "ai_score": sc.ai,
                            "ai_reason": sc.ai_reason,
                            "breakdown": {
                                "components": sc.rule.components,
                                "reasons": sc.rule.reasons,
                                "weights": crit.weights,
                                "ai_status": sc.ai_status,
                                "ai_prompt": PROMPT_VERSION if sc.ai is not None else None,
                            },
                        }
                        for i, sc in enumerate(ranked[start : start + 500], start)
                    ]
                )
            )
        stats |= {
            "leads": len(ranked),
            "below_min_score": len(scored) - len([sc for sc in scored if sc.final >= min_score]),
        }
        if ranked:
            stats["score_max"] = ranked[0].final
            stats["score_median"] = ranked[len(ranked) // 2].final
        await s.execute(
            update(LeadList)
            .where(LeadList.id == list_id)
            .values(status="completed", completed_at=func.now(), stats=stats)
        )
        s.add(
            DomainEvent(
                type="lead_list.completed", payload={"list_id": str(list_id), "leads": len(ranked)}
            )
        )
    log.info(
        "lead_list.completed",
        tenant_id=str(tenant_id),
        list_id=str(list_id),
        **{k: v for k, v in stats.items() if isinstance(v, int)},
    )
    return stats


async def mark_list_failed(tenant_id: UUID, list_id: UUID, error: str) -> None:
    async with tenant_session(tenant_id) as s:
        await s.execute(
            update(LeadList)
            .where(LeadList.id == list_id, LeadList.status != "cancelled")
            .values(status="failed", error=error[:1000], completed_at=func.now())
        )
