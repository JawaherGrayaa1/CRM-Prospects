"""Connector contract (EF-25): every prospect source implements `SourceConnector`.
Adding a provider (Google Places, a B2B API, a licensed directory, CSV import) means adding
one class and registering it; the pipeline, dedupe and scoring never change."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from sqlalchemy.ext.asyncio import AsyncSession


@dataclass(frozen=True)
class SearchQuery:
    sectors: tuple[str, ...] = ()
    categories: tuple[str, ...] = ()
    governorates: tuple[str, ...] = ()
    keywords: tuple[str, ...] = ()
    exclude_keywords: tuple[str, ...] = ()


@dataclass
class CandidateRecord:
    """One record from one source, already normalised (E.164 phones, lower-case emails)."""

    source: str
    source_id: str
    name: str
    name_norm: str
    lat: float | None
    lon: float | None
    category: str | None = None
    sectors: list[str] = field(default_factory=list)
    governorate_code: str | None = None
    locality: str | None = None
    delegation: str | None = None
    address: str | None = None
    domain: str | None = None
    websites: list[str] = field(default_factory=list)
    phones: list[str] = field(default_factory=list)
    emails: list[str] = field(default_factory=list)
    socials: list[str] = field(default_factory=list)
    source_confidence: float | None = None
    source_release: str | None = None


class SourceConnector(Protocol):
    key: str
    # How much we trust values from this source by default (0-1), used in confidence.
    reliability: float

    async def search(
        self, session: AsyncSession, query: SearchQuery, limit: int
    ) -> list[CandidateRecord]: ...

    async def count(self, session: AsyncSession, query: SearchQuery) -> int: ...
