"""Deterministic, explainable ICP scoring (0-100).

Pure functions over plain data so they are trivially unit-testable. Each component is
scored 0..1 and weighted; the breakdown is stored on the lead so the UI can show *why*
a lead ranks where it does (spec 5.1: "l'IA s'explique").
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.modules.places.text import normalize_text

DEFAULT_WEIGHTS: dict[str, float] = {
    "fit": 35.0,  # sector / category / keyword match
    "location": 20.0,  # governorate / locality match
    "contactability": 30.0,  # do we have a way to reach them?
    "data_quality": 15.0,  # source confidence and cross-source corroboration
}


@dataclass(frozen=True)
class IcpCriteria:
    sectors: frozenset[str] = frozenset()
    categories: frozenset[str] = frozenset()
    governorates: frozenset[str] = frozenset()
    localities: tuple[str, ...] = ()
    keywords: tuple[str, ...] = ()
    weights: dict[str, float] = field(default_factory=lambda: dict(DEFAULT_WEIGHTS))


@dataclass(frozen=True)
class CompanyFeatures:
    name_norm: str
    category: str | None
    sectors: frozenset[str]
    governorate_code: str | None
    locality_text: str  # locality + delegation + address, normalised
    email_labels: tuple[str, ...]  # generic | nominative | personal
    phone_labels: tuple[str, ...]  # mobile | fixed | other
    has_website: bool
    has_social: bool
    sources: frozenset[str]
    best_source_confidence: float | None
    website_text: str = ""  # what its website says it does, normalised


@dataclass(frozen=True)
class RuleScore:
    score: int
    components: dict[str, float]
    reasons: list[str]


def normalize_weights(w: dict[str, float] | None) -> dict[str, float]:
    merged = dict(DEFAULT_WEIGHTS)
    for k, v in (w or {}).items():
        if k in merged and isinstance(v, int | float) and v >= 0:
            merged[k] = float(v)
    total = sum(merged.values())
    if total <= 0:
        return dict(DEFAULT_WEIGHTS)
    return {k: v * 100.0 / total for k, v in merged.items()}


def _fit(icp: IcpCriteria, c: CompanyFeatures, reasons: list[str]) -> float:
    targeted = bool(icp.sectors or icp.categories or icp.keywords)
    if not targeted:
        return 0.5
    s = 0.0
    hit = icp.sectors & c.sectors
    if hit:
        s = max(s, 1.0)
        reasons.append(f"sector match: {', '.join(sorted(hit))}")
    if c.category and c.category in icp.categories:
        s = max(s, 1.0)
        reasons.append(f"category match: {c.category}")
    kws = [k for k in (normalize_text(k) for k in icp.keywords) if k and k in c.name_norm]
    if kws:
        s = max(s, 0.8) if s < 1.0 else 1.0
        reasons.append(f"keyword in name: {', '.join(kws)}")
    elif s == 0:
        words = f" {c.website_text} "
        on_site = [k for k in map(normalize_text, icp.keywords) if k and f" {k} " in words]
        if on_site:
            s = 0.6
            reasons.append(f"keyword on website: {', '.join(on_site)}")
    return s


def _location(icp: IcpCriteria, c: CompanyFeatures, reasons: list[str]) -> float:
    if icp.localities:
        for loc in icp.localities:
            n = normalize_text(loc)
            if n and n in c.locality_text:
                reasons.append(f"in {loc}")
                return 1.0
        if icp.governorates and c.governorate_code in icp.governorates:
            return 0.6
        return 0.2
    if icp.governorates:
        if c.governorate_code in icp.governorates:
            reasons.append(f"in target governorate {c.governorate_code}")
            return 1.0
        return 0.0
    return 1.0


def _contactability(c: CompanyFeatures, reasons: list[str]) -> float:
    s = 0.0
    if "nominative" in c.email_labels:
        s += 0.45
        reasons.append("named business email")
    elif "generic" in c.email_labels:
        s += 0.35
        reasons.append("generic business email")
    elif "personal" in c.email_labels:
        s += 0.25
        reasons.append("email (free mailbox)")
    if "mobile" in c.phone_labels:
        s += 0.30
        reasons.append("mobile phone")
    elif c.phone_labels:
        s += 0.25
        reasons.append("landline phone")
    if c.has_website:
        s += 0.20
    elif c.has_social:
        s += 0.10
    if s == 0:
        reasons.append("no contact found")
    return min(s, 1.0)


def _quality(c: CompanyFeatures, reasons: list[str]) -> float:
    base = c.best_source_confidence if c.best_source_confidence is not None else 0.5
    if len(c.sources) >= 2:
        base += 0.2
        reasons.append(f"confirmed by {len(c.sources)} sources")
    return max(0.0, min(base, 1.0))


def score(icp: IcpCriteria, c: CompanyFeatures) -> RuleScore:
    reasons: list[str] = []
    comps = {
        "fit": _fit(icp, c, reasons),
        "location": _location(icp, c, reasons),
        "contactability": _contactability(c, reasons),
        "data_quality": _quality(c, reasons),
    }
    w = normalize_weights(icp.weights)
    total = sum(comps[k] * w[k] for k in comps)
    return RuleScore(
        score=int(round(max(0.0, min(total, 100.0)))),
        components={k: round(v, 3) for k, v in comps.items()},
        reasons=reasons,
    )
