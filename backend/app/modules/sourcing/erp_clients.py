"""The clients of the ERP as a prospect source, active or not, to sell them something new.

The ERP does not say what a client does, and rarely where it is. With a sector, category or
keyword in the profile, a client is kept when its name shows it, or when another source found
the same company (same phone or website): that source knows its activity. The others are
counted, so the user can be told. A profile without any of these gets every client."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable

from app.modules.erp.client import phones_of
from app.modules.places.text import domain_of, normalize_email, normalize_name, normalize_text
from app.modules.sourcing.base import CandidateRecord, SearchQuery
from app.modules.sourcing.registry import ERP_SOURCE
from app.modules.websearch.assess import find_governorate, has_phrase, sectors_in

# A phone or domain shared by more names than this was typed to fill the form ("11111111",
# the reseller's own domain): it identifies nobody, and would merge unrelated clients.
MAX_NAMES_PER_KEY = 3


def candidates(
    clients: list[dict], q: SearchQuery, found: Iterable[CandidateRecord] = ()
) -> tuple[list[CandidateRecord], int]:
    """The clients to add to `found`, and how many were left out because nothing shows that
    they match the profile."""
    keywords = [k for k in map(normalize_text, q.keywords) if k]
    categories = [normalize_text(c.replace("_", " ")) for c in q.categories]
    unwanted = [k for k in map(normalize_text, q.exclude_keywords) if k]
    targeted = bool(q.sectors or keywords or categories)
    known = {key for r in found for key in (r.domain, *r.phones) if key}
    out, unknown = [], 0
    for r in _records(clients):
        text = normalize_text(r.name)
        if any(w in text for w in unwanted):
            continue
        if q.governorates and r.governorate_code and r.governorate_code not in q.governorates:
            continue
        r.sectors = sectors_in(text, list(q.sectors))
        if (
            not targeted
            or r.sectors
            or any(k in text for k in keywords)
            or any(has_phrase(text, c) for c in categories)
            or not known.isdisjoint((r.domain, *r.phones))
        ):
            out.append(r)
        else:
            unknown += 1
    return out, unknown


def _records(clients: list[dict]) -> list[CandidateRecord]:
    records = []
    names: dict[str, set[str]] = defaultdict(set)  # phone or domain -> clients using it
    for c in clients:
        name = (c.get("name") or "").strip()
        name_norm = normalize_name(name)
        if not name_norm:
            continue
        addresses = c.get("tiers_address") or []
        raw = [c.get("email"), *(a.get("email") for a in addresses)]
        emails = list(dict.fromkeys(e for e in map(normalize_email, raw) if e))
        site = domain_of(c.get("web"))
        places = [str(a.get(k) or "") for a in addresses for k in ("city", "location")]
        r = CandidateRecord(
            source=ERP_SOURCE,
            source_id=str(c.get("uuid") or c.get("id")),
            name=name,
            name_norm=name_norm,
            lat=None,
            lon=None,
            governorate_code=find_governorate(places, {}, frozenset()),
            domain=site
            or next(filter(None, (domain_of(e.partition("@")[2]) for e in emails)), None),
            websites=[f"https://{site}"] if site else [],
            phones=phones_of(c),
            emails=emails,
        )
        for key in (r.domain, *r.phones):
            if key:
                names[key].add(name_norm)
        records.append(r)
    for r in records:
        r.phones = [p for p in r.phones if len(names[p]) <= MAX_NAMES_PER_KEY]
        if r.domain and len(names[r.domain]) > MAX_NAMES_PER_KEY:
            r.domain, r.websites = None, []
    return records
