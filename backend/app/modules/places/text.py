"""Normalisation helpers shared by loaders, dedupe and scoring."""

from __future__ import annotations

import re
from urllib.parse import urlsplit

import phonenumbers
from unidecode import unidecode

_WS = re.compile(r"\s+")
_NON_ALNUM = re.compile(r"[^0-9a-z؀-ۿ ]+")
# Legal-form and filler words that should not drive name similarity.
_STOPWORDS = {
    "sarl",
    "suarl",
    "sa",
    "sas",
    "ste",
    "societe",
    "ets",
    "etablissement",
    "etablissements",
    "cie",
    "co",
    "company",
    "ltd",
    "the",
    "le",
    "la",
    "les",
    "de",
    "des",
    "du",
    "et",
    "and",
    "tunisie",
    "tunisia",
    "tn",
}


def normalize_text(s: str | None) -> str:
    """Lowercase, strip accents (Latin only; Arabic script is kept), collapse spaces."""
    if not s:
        return ""
    s = s.strip().lower()
    # unidecode would transliterate Arabic too; only apply it to Latin-script text.
    if not re.search(r"[؀-ۿ]", s):
        s = unidecode(s)
    s = _NON_ALNUM.sub(" ", s)
    return _WS.sub(" ", s).strip()


def normalize_name(s: str | None) -> str:
    tokens = [t for t in normalize_text(s).split() if t not in _STOPWORDS]
    return " ".join(tokens)


_SOCIAL_HOSTS = (
    "facebook.com",
    "fb.com",
    "instagram.com",
    "linkedin.com",
    "twitter.com",
    "x.com",
    "tiktok.com",
    "youtube.com",
    "wa.me",
    "whatsapp.com",
    "google.com",
    "goo.gl",
    "linktr.ee",
    "bit.ly",
    "sites.google.com",
    "business.site",
    "wixsite.com",
    "blogspot.com",
    "wordpress.com",
    "jimdo.com",
    "tripadvisor.com",
    "booking.com",
)


def domain_of(url: str | None) -> str | None:
    """Registrable-ish domain for a company website, or None for social/hosting URLs and mail
    providers (some places give "http://gmail.com" as their website)."""
    if not url:
        return None
    u = url.strip()
    if "://" not in u:
        u = "http://" + u
    try:
        host = (urlsplit(u).hostname or "").lower().rstrip(".")
    except ValueError:
        return None
    if not host or "." not in host:
        return None
    host = host.removeprefix("www.")
    if any(host == h or host.endswith("." + h) for h in (*_SOCIAL_HOSTS, *FREE_MAIL_DOMAINS)):
        return None
    return host


def normalize_url(url: str | None) -> str | None:
    if not url:
        return None
    u = url.strip()
    if not u:
        return None
    if "://" not in u:
        u = "https://" + u
    return u


def normalize_phone(raw: str | None, region: str = "TN") -> tuple[str, str] | None:
    """Return (E.164, type) with type in {'mobile','fixed','other'}, or None if invalid.
    EF-SRC-07: every number is stored in E.164 with its type."""
    if not raw:
        return None
    try:
        num = phonenumbers.parse(raw, region)
    except phonenumbers.NumberParseException:
        return None
    if not phonenumbers.is_valid_number(num):
        return None
    t = phonenumbers.number_type(num)
    kind = {
        phonenumbers.PhoneNumberType.MOBILE: "mobile",
        phonenumbers.PhoneNumberType.FIXED_LINE: "fixed",
        phonenumbers.PhoneNumberType.FIXED_LINE_OR_MOBILE: "fixed",
    }.get(t, "other")
    return phonenumbers.format_number(num, phonenumbers.PhoneNumberFormat.E164), kind


_EMAIL_RE = re.compile(r"^[a-z0-9._%+\-]+@[a-z0-9.\-]+\.[a-z]{2,24}$")
GENERIC_LOCALPARTS = {
    "contact",
    "info",
    "infos",
    "hello",
    "bonjour",
    "admin",
    "office",
    "sales",
    "commercial",
    "service",
    "services",
    "support",
    "reservation",
    "reservations",
    "booking",
    "accueil",
    "direction",
    "secretariat",
    "rh",
    "hr",
    "jobs",
    "recrutement",
    "marketing",
    "mail",
    "email",
    "export",
    "vente",
    "ventes",
    "client",
    "clients",
    "team",
    "communication",
}
FREE_MAIL_DOMAINS = {
    "gmail.com",
    "googlemail.com",
    "yahoo.com",
    "yahoo.fr",
    "hotmail.com",
    "hotmail.fr",
    "hotmail.it",
    "outlook.com",
    "outlook.fr",
    "live.com",
    "live.fr",
    "icloud.com",
    "topnet.tn",
    "planet.tn",
    "gnet.tn",
    "aol.com",
    "msn.com",
    "ymail.com",
    "protonmail.com",
    "proton.me",
    "gmx.com",
    "gmx.fr",
}


def normalize_email(raw: str | None) -> str | None:
    if not raw:
        return None
    e = raw.strip().lower().removeprefix("mailto:").split("?")[0]
    if not _EMAIL_RE.match(e):
        return None
    if e.endswith((".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg")):
        return None
    if any(bad in e for bad in ("example.", "sentry", "wixpress", "domain.com", "email.com")):
        return None
    return e


def classify_email(email: str, company_domain: str | None = None) -> str:
    """'generic' (contact@), 'personal' (free mailbox, EF-SRC-05) or 'nominative'."""
    local, _, dom = email.partition("@")
    if dom in FREE_MAIL_DOMAINS:
        return "personal"
    if local in GENERIC_LOCALPARTS or local.split(".")[0] in GENERIC_LOCALPARTS:
        return "generic"
    return "nominative"
