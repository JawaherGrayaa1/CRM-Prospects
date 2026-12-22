"""Turn an ICP into a short list of web search queries."""

from __future__ import annotations

from app.modules.places.geo import GOVERNORATES
from app.modules.places.sectors import SECTORS

# What to type for each sector: the word companies use for themselves, most common first.
_TERMS: dict[str, tuple[str, ...]] = {
    "restaurants": ("restaurant", "pizzeria"),
    "cafes": ("salon de thé", "café"),
    "hotels": ("hôtel", "maison d'hôtes"),
    "travel": ("agence de voyage", "excursions"),
    "health_clinics": ("clinique", "cabinet médical"),
    "labs_imaging": ("laboratoire d'analyses", "centre de radiologie"),
    "pharmacies": ("pharmacie", "parapharmacie"),
    "beauty_wellness": ("centre esthétique", "spa"),
    "fitness": ("salle de sport", "fitness"),
    "education": ("école privée", "centre de formation"),
    "fashion_retail": ("boutique vêtements", "prêt à porter"),
    "retail_general": ("magasin",),
    "food_retail": ("pâtisserie", "boulangerie"),
    "electronics_it_retail": ("vente matériel informatique", "électronique"),
    "home_construction": ("entreprise de construction", "matériaux de construction"),
    "real_estate": ("agence immobilière", "promoteur immobilier"),
    "automotive": ("garage automobile", "location de voiture"),
    "professional_services": ("bureau d'études", "cabinet de conseil"),
    "corporate_offices": ("groupe siège social",),
    "finance_insurance": ("assurance", "leasing"),
    "industry_manufacturing": ("usine fabrication", "société industrielle"),
    "it_tech": ("société informatique", "développement logiciel"),
    "logistics_transport": ("transport logistique", "transit"),
    "agriculture_food_industry": ("société agroalimentaire", "huile d'olive"),
    "events": ("agence événementielle", "traiteur"),
    "pets": ("clinique vétérinaire",),
}
# Without this, the first page is mostly directories and booking sites. Compared on real
# DuckDuckGo results on 2026-12-22.
_SUFFIX = "Tunisie site officiel contact"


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
    sectors = [
        _TERMS.get(k, (SECTORS[k].label_fr,)) for k in icp.get("sectors") or [] if k in SECTORS
    ]
    terms = _unique(
        list(icp.get("keywords") or [])
        + [t[0] for t in sectors]
        + [c.replace("_", " ") for c in icp.get("categories") or []]
        + [word for t in sectors for word in t[1:]]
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
    queries = [" ".join(f"{term} {place} {_SUFFIX}".split()) for term, place in pairs]
    return queries[:limit], len(queries)
