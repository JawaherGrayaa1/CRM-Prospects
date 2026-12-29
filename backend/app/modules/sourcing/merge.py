"""Cross-source entity resolution: turn per-source records into merged companies.

Two records are the same company when they share a website domain, share a phone
number, or have very similar names within ~150 m. A record without coordinates (found on
the web, or in a directory without a pin) can also match on its exact name within a
governorate. Matching uses union-find over those edges, with a spatial grid so name
comparisons stay local (O(n) neighbourhoods rather than O(n^2) over a whole governorate).
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from rapidfuzz import fuzz

from app.modules.places.geo import haversine_m
from app.modules.sourcing.base import CandidateRecord

NAME_SIMILARITY = 88  # token_set_ratio threshold, 0-100
MAX_DISTANCE_M = 150.0
_CELL = 0.002  # ~200 m grid in degrees


@dataclass
class ContactValue:
    kind: str  # email | phone | website | social
    value: str
    sources: list[dict] = field(default_factory=list)  # [{source, source_id}]


@dataclass
class MergedCompany:
    records: list[CandidateRecord]
    name: str
    name_norm: str
    domain: str | None
    category: str | None
    sectors: list[str]
    governorate_code: str | None
    locality: str | None
    delegation: str | None
    address: str | None
    lat: float | None
    lon: float | None
    contacts: list[ContactValue]

    @property
    def sources(self) -> set[str]:
        return {r.source for r in self.records}

    @property
    def best_source_confidence(self) -> float | None:
        vals = [r.source_confidence for r in self.records if r.source_confidence is not None]
        return max(vals) if vals else None

    def dedupe_key(self) -> str:
        if self.domain:
            return f"d:{self.domain}"
        phones = sorted(c.value for c in self.contacts if c.kind == "phone")
        if phones:
            return f"p:{phones[0]}"
        if self.lat is not None and self.lon is not None:
            return f"n:{self.name_norm}@{self.lat:.3f},{self.lon:.3f}"
        return f"n:{self.name_norm}"


class _UF:
    def __init__(self, n: int):
        self.p = list(range(n))

    def find(self, i: int) -> int:
        while self.p[i] != i:
            self.p[i] = self.p[self.p[i]]
            i = self.p[i]
        return i

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[max(ra, rb)] = min(ra, rb)


def _same_place(a: CandidateRecord, b: CandidateRecord) -> bool:
    if a.lat is None or b.lat is None:
        return False
    if haversine_m(a.lat, a.lon, b.lat, b.lon) > MAX_DISTANCE_M:
        return False
    if not a.name_norm or not b.name_norm:
        return False
    return fuzz.token_set_ratio(a.name_norm, b.name_norm) >= NAME_SIMILARITY


# Prefer richer, more reliable sources when choosing the display name / category.
_SOURCE_PRIORITY = {"overture": 0, "annupro": 1, "osm": 2, "web": 3, "erp": 4}


def _compatible(a: CandidateRecord, b: CandidateRecord) -> bool:
    """Two records with different company websites are different companies, even if they
    share a switchboard number or a similar name (e.g. clinics of one group)."""
    return not (a.domain and b.domain and a.domain != b.domain)


def merge_records(records: list[CandidateRecord]) -> list[MergedCompany]:
    n = len(records)
    uf = _UF(n)
    by_domain: dict[str, int] = {}
    by_phone: dict[str, int] = {}
    grid: dict[tuple[int, int], list[int]] = defaultdict(list)

    for i, r in enumerate(records):
        if r.domain:
            if r.domain in by_domain:
                uf.union(i, by_domain[r.domain])
            else:
                by_domain[r.domain] = i
        for ph in r.phones:
            if ph in by_phone:
                if _compatible(r, records[by_phone[ph]]):
                    uf.union(i, by_phone[ph])
            else:
                by_phone[ph] = i
        if r.lat is not None:
            cx, cy = int(r.lon / _CELL), int(r.lat / _CELL)
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for j in grid.get((cx + dx, cy + dy), ()):
                        if _compatible(r, records[j]) and _same_place(r, records[j]):
                            uf.union(i, j)
            grid[(cx, cy)].append(i)

    _match_by_name(records, uf)

    groups: dict[int, list[CandidateRecord]] = defaultdict(list)
    for i, r in enumerate(records):
        groups[uf.find(i)].append(r)
    return [_build(g) for g in groups.values()]


def _match_by_name(records: list[CandidateRecord], uf: _UF) -> None:
    """Attach records without coordinates to the one company of that name in the same
    governorate. Several such companies (branches of a chain) are ambiguous: no match."""
    located: dict[tuple[str, str], list[int]] = defaultdict(list)
    for i, r in enumerate(records):
        if r.lat is not None and r.name_norm and r.governorate_code:
            located[(r.name_norm, r.governorate_code)].append(i)
    for i, r in enumerate(records):
        if r.lat is None and r.name_norm and r.governorate_code:
            same = located.get((r.name_norm, r.governorate_code), [])
            if len({uf.find(j) for j in same}) == 1:
                if all(_compatible(r, records[j]) for j in same):
                    uf.union(i, same[0])


def _build(group: list[CandidateRecord]) -> MergedCompany:
    group = sorted(
        group,
        key=lambda r: (_SOURCE_PRIORITY.get(r.source, 9), -(r.source_confidence or 0)),
    )
    primary = group[0]
    contacts: dict[tuple[str, str], ContactValue] = {}

    def add(kind: str, value: str, r: CandidateRecord) -> None:
        cv = contacts.setdefault((kind, value), ContactValue(kind, value))
        ref = {"source": r.source, "source_id": r.source_id}
        if r.source_release:
            ref["release"] = r.source_release
        if ref not in cv.sources:
            cv.sources.append(ref)

    for r in group:
        for e in r.emails:
            add("email", e, r)
        for p in r.phones:
            add("phone", p, r)
        for w in r.websites:
            add("website", w, r)
        for s in r.socials:
            add("social", s, r)

    sectors = sorted({s for r in group for s in r.sectors})
    first = lambda attr: next((getattr(r, attr) for r in group if getattr(r, attr)), None)  # noqa: E731
    return MergedCompany(
        records=group,
        name=primary.name,
        name_norm=primary.name_norm,
        domain=first("domain"),
        category=first("category"),
        sectors=sectors,
        governorate_code=first("governorate_code"),
        locality=first("locality"),
        delegation=first("delegation"),
        address=first("address"),
        lat=primary.lat,
        lon=primary.lon,
        contacts=list(contacts.values()),
    )
