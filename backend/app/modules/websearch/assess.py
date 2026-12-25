"""Decide whether a website found by a search engine is a company this ICP targets.

A search engine also returns directories, articles, marketplaces and foreign companies.
Everything here is deterministic: a site is kept only when its own pages show that it is
in Tunisia, in a targeted governorate (or in none we can recognise), and about a targeted
sector or keyword.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from rapidfuzz import fuzz

from app.modules.places.geo import GOVERNORATES
from app.modules.places.sectors import SECTORS
from app.modules.places.text import normalize_name, normalize_text

# Sites that list companies, or are not companies one prospects. Subdomains included.
_NOT_A_COMPANY_SITE = (
    "pagesjaunes.com.tn",
    "pagesjaunes.tn",
    "annuaire.tn",
    "annuairetunisie.com",
    "tunisie-annuaire.com",
    "tunisieindustrie.nat.tn",
    "infobel.com",
    "petitfute.com",
    "tunisieguide.com",
    "tunisieindex.com",
    "tunisie-actualite.com",
    "ween.tn",
    "trouver.tn",
    "bonnes-adresses.tn",
    "tunibusiness.com.tn",
    "ben-arous.com",
    "dnb.com",
    "engineering10.com",
    "findglocal.com",
    "gifex.com",
    "clinique.tn",
    "cliniquetunisie.com",
    "tunisiemedicale.com",
    "tunisiebooking.com",
    "lastminute.com",
    "hotelsinsousse.com",
    "cetime.tn",
    "ccicentre.org.tn",
    "kompass.com",
    "europages.com",
    "europages.fr",
    "goafricaonline.com",
    "businesslist.tn",
    "yellowpages.com",
    "yelp.com",
    "yelp.fr",
    "foursquare.com",
    "cylex.tn",
    "med.tn",
    "dabadoc.com",
    "tayara.tn",
    "tunisie-annonce.com",
    "mubawab.tn",
    "jumia.com.tn",
    "tanitjobs.com",
    "keejob.com",
    "farojob.net",
    "emploitunisie.com",
    "glassdoor.com",
    "indeed.com",
    "hotels.com",
    "expedia.com",
    "expedia.fr",
    "agoda.com",
    "trivago.com",
    "trivago.fr",
    "airbnb.com",
    "airbnb.fr",
    "kayak.com",
    "kayak.fr",
    "tripadvisor.fr",
    "restaurantguru.com",
    "wikipedia.org",
    "wikidata.org",
    "wikimedia.org",
    "openstreetmap.org",
    "mapcarta.com",
    "waze.com",
    "apple.com",
    "amazon.com",
    "amazon.fr",
    "pinterest.com",
    "reddit.com",
    "quora.com",
    "medium.com",
    "scribd.com",
    "slideshare.net",
    "issuu.com",
    "archive.org",
    "bing.com",
    "yahoo.com",
    "duckduckgo.com",
    "gov.tn",
    "nat.tn",
    "rnu.tn",
)
MAX_COMPANY_PHONES = 12  # more numbers than this on a few pages: it is a directory
# Catalogue keywords that say nothing on a web page ("web", "contact our group").
_WEAK_KEYWORDS = {"it", "dr", "web", "mode", "mobile", "tour", "group", "data", "store", "shop"}


_LISTING_TITLE = re.compile(
    r"\b(annuaire|repertoire|directory|comparateur|petites annonces)\b"
    r"|^(la )?liste (des|de) |\b(top \d+|(les|\d+) meilleure?s)\b"
)


def looks_like_listing(title: str) -> bool:
    """A page about many companies ("Liste des cliniques à Sfax", "Top 10...")."""
    return _LISTING_TITLE.search(normalize_text(title)) is not None


def is_company_domain(domain: str) -> bool:
    return not any(domain == d or domain.endswith("." + d) for d in _NOT_A_COMPANY_SITE)


@dataclass(frozen=True)
class SiteFacts:
    """What we know about one website, from its own pages (or from an earlier search)."""

    domain: str
    title: str = ""
    summary: str = ""
    text: str = ""
    addresses: tuple[str, ...] = ()
    site_name: str | None = None
    phone_count: int = 0
    governorate_code: str | None = None  # when already established


@dataclass
class Verdict:
    keep: bool
    reason: str  # why it was dropped: directory | not_tunisia | off_target | elsewhere | excluded
    sectors: list[str] = field(default_factory=list)
    governorate_code: str | None = None
    locality: str | None = None


def _norm(text: str) -> str:
    """normalize_text() for whole pages. It keeps accents when a string contains Arabic,
    so the Arabic and Latin runs of a bilingual page are normalised separately."""
    runs = re.split(r"([\u0600-\u06ff]+)", text)
    return " ".join(filter(None, map(normalize_text, runs)))


def has_phrase(text: str, phrase: str) -> bool:
    """Whole-word match that also accepts a plural; both sides normalised."""
    return bool(phrase) and re.search(rf"(?<!\w){re.escape(phrase)}s?(?!\w)", text) is not None


def sectors_in(text: str, keys: list[str], label: str = "") -> list[str]:
    """Which of these sectors a normalised text is about. `label`: a domain name, where words
    are glued together."""
    out = []
    for key in keys:
        words = {normalize_text(k) for k in SECTORS[key].keywords} if key in SECTORS else set()
        words -= _WEAK_KEYWORDS
        if any(has_phrase(text, w) or (len(w) >= 5 and w in label) for w in words):
            out.append(key)
    return out


def _place_name(name: str) -> str:
    return normalize_text(name).removeprefix("le ")


def find_governorate(
    texts: list[str], localities: dict[str, str], preferred: frozenset[str]
) -> str | None:
    """Governorate named in the first text that names any (pass the most reliable first).
    Several names in one text: a targeted one wins if it is about as frequent as any other
    (not just "we deliver to Sousse"), then the most frequent, else unknown."""
    names: dict[str, str] = {}
    for code, (fr, ar) in GOVERNORATES.items():
        names[_place_name(fr)] = code
        if code != "TN-11":  # in Arabic, Tunis and Tunisia are the same word
            names[normalize_text(ar)] = code
    for raw in texts:
        t = _norm(raw)
        if not t:
            continue
        words = t.split()
        counts: Counter[str] = Counter()
        # One pass over 1- to 3-word groups, so thousands of localities stay cheap.
        for n in (1, 2, 3):
            for i in range(len(words) - n + 1):
                gram = " ".join(words[i : i + n])
                code = names.get(gram) or localities.get(gram)
                if code:
                    counts[code] += 1
        if not counts:
            continue
        top = counts.most_common(2)
        wanted = [c for c, n in counts.most_common() if c in preferred and 2 * n >= top[0][1]]
        if wanted:
            return wanted[0]
        if len(top) == 1 or top[0][1] > top[1][1]:
            return top[0][0]
        return None
    return None


def assess(icp: dict, site: SiteFacts, localities: dict[str, str]) -> Verdict:
    if site.phone_count > MAX_COMPANY_PHONES or looks_like_listing(site.title):
        return Verdict(False, "directory")
    label = site.domain.split(".")[0].replace("-", "")
    topic = _norm(" ".join([site.domain.split(".")[0], site.title, site.summary]))
    everything = _norm(" ".join([site.title, site.summary, site.text, *site.addresses]))

    if any(has_phrase(topic, normalize_text(k)) for k in icp.get("exclude_keywords") or []):
        return Verdict(False, "excluded")

    in_tunisia = (
        site.domain.endswith(".tn")
        or any(has_phrase(everything, w) for w in ("tunisie", "tunisia", "تونس"))
        or re.search(r"(?:\+|00)\s?216", " ".join([site.summary, site.text])) is not None
    )
    if not in_tunisia:
        return Verdict(False, "not_tunisia")

    sectors = sectors_in(topic, icp.get("sectors") or [], label)
    other = [normalize_text(k) for k in icp.get("keywords") or []]
    other += [normalize_text(c.replace("_", " ")) for c in icp.get("categories") or []]
    if not sectors and not any(has_phrase(topic, k) for k in other):
        return Verdict(False, "off_target")

    targets = frozenset(icp.get("governorates") or ())
    gov = site.governorate_code or find_governorate(
        [" ".join(site.addresses), site.title, site.text or site.summary], localities, targets
    )
    if targets and gov and gov not in targets:
        return Verdict(False, "elsewhere", sectors, gov)
    locality = next(
        (loc for loc in icp.get("localities") or [] if has_phrase(everything, normalize_text(loc))),
        None,
    )
    return Verdict(True, "", sectors, gov, locality)


_BORING_TITLES = {"accueil", "home", "homepage", "bienvenue", "welcome", "page d accueil", "index"}


def company_name(site: SiteFacts) -> str:
    """The name the site gives itself, else the part of its title closest to the domain."""
    label = site.domain.split(".")[0]
    if site.site_name and normalize_name(site.site_name):
        return site.site_name[:200]
    parts = [p.strip() for p in re.split(r"\s+[-–—:]\s+|[|•·»]", site.title)]
    parts = [p for p in parts if normalize_name(p) and normalize_text(p) not in _BORING_TITLES]
    flat = label.replace("-", "")
    scored = [
        (fuzz.partial_ratio(flat, normalize_text(p).replace(" ", "")), -len(p), p)
        for p in parts
        if len(p) <= 80
    ]
    if scored and max(scored)[0] >= 70:
        return max(scored)[2]
    return label.replace("-", " ").title()
