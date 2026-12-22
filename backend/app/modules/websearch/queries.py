"""Turn an ICP into a short list of web search queries."""

from __future__ import annotations

from app.modules.places.geo import GOVERNORATES
from app.modules.places.sectors import SECTORS


def _unique(values: list[str]) -> list[str]:
    seen: dict[str, str] = {}
    for v in values:
        v = " ".join(v.split())
        if v:
            seen.setdefault(v.lower(), v)
    return list(seen.values())


def build_queries(icp: dict, limit: int) -> tuple[list[str], int]:
    """Returns (queries to run, how many it would take to cover everything).

    Terms and places are rotated against each other, so when the limit cuts the list
    short, every sector and as many places as possible have still been searched."""
    terms = _unique(
        list(icp.get("keywords") or [])
        + [SECTORS[k].label_fr for k in icp.get("sectors") or [] if k in SECTORS]
        + [c.replace("_", " ") for c in icp.get("categories") or []]
    )
    if not terms:  # an ICP with no criteria: nothing meaningful to type in an engine
        return [], 0
    places = _unique(
        list(icp.get("localities") or [])
        or [GOVERNORATES[g][0] for g in icp.get("governorates") or [] if g in GOVERNORATES]
    ) or [""]
    pairs = [
        (term, places[(i + shift) % len(places)])
        for shift in range(len(places))
        for i, term in enumerate(terms)
    ]
    queries = [" ".join(f"{term} {place} Tunisie".split()) for term, place in pairs]
    return queries[:limit], len(queries)
