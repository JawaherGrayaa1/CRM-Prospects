"""Connector over the local reference `places` table (Overture, Annu-Pro and OSM extracts)."""

from __future__ import annotations

from sqlalchemy import Select, and_, func, not_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Place
from app.modules.places.text import normalize_text
from app.modules.sourcing.base import CandidateRecord, SearchQuery


class PlacesTableConnector:
    def __init__(self, source: str, reliability: float):
        self.key = source
        self.reliability = reliability

    def _where(self, q: SearchQuery):
        conds = [Place.source == self.key]
        what = []
        if q.sectors:
            what.append(Place.sectors.overlap(list(q.sectors)))
        if q.categories:
            what.append(Place.category.in_(list(q.categories)))
        for kw in q.keywords:
            k = normalize_text(kw)
            if k:
                what.append(Place.name_norm.ilike(f"%{k}%"))
        if what:
            conds.append(or_(*what))
        if q.governorates:
            conds.append(Place.governorate_code.in_(list(q.governorates)))
        for kw in q.exclude_keywords:
            k = normalize_text(kw)
            if k:
                conds.append(not_(Place.name_norm.ilike(f"%{k}%")))
        return and_(*conds)

    def _select(self, q: SearchQuery) -> Select:
        contact_rank = (
            func.cardinality(Place.emails) * 3
            + func.cardinality(Place.phones) * 2
            + func.coalesce(func.cardinality(Place.websites), 0)
        )
        return (
            select(Place)
            .where(self._where(q))
            # Deterministic, and when we must truncate we keep the most contactable.
            .order_by(contact_rank.desc(), Place.source_confidence.desc().nulls_last(), Place.id)
        )

    async def count(self, session: AsyncSession, query: SearchQuery) -> int:
        return (
            await session.execute(select(func.count()).select_from(Place).where(self._where(query)))
        ).scalar_one()

    async def search(
        self, session: AsyncSession, query: SearchQuery, limit: int
    ) -> list[CandidateRecord]:
        rows = (await session.execute(self._select(query).limit(limit))).scalars().all()
        return [
            CandidateRecord(
                source=p.source,
                source_id=p.source_id,
                source_release=p.source_release,
                name=p.name,
                name_norm=p.name_norm,
                lat=p.lat,
                lon=p.lon,
                category=p.category,
                sectors=list(p.sectors or []),
                governorate_code=p.governorate_code,
                locality=p.locality,
                delegation=p.delegation,
                address=p.address,
                domain=p.domain,
                websites=list(p.websites or []),
                phones=list(p.phones or []),
                emails=list(p.emails or []),
                socials=list(p.socials or []),
                source_confidence=p.source_confidence,
            )
            for p in rows
        ]
