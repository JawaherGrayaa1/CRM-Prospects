"""Deterministic checks on every email, whoever wrote it (EF-43). The model is asked to
respect the same rules, but nothing relies on it doing so.

A blocking issue prevents approval. A warning is shown to the reviewer, who decides:
these checks can be wrong about a legitimate edit made by a person."""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass

from app.modules.drafting.profile import SenderProfile
from app.modules.places.text import normalize_text

SUBJECT_MAX_CHARS = 90

_PLACEHOLDER = re.compile(r"\{\{.*?\}\}|\{[a-z_ ]+\}|\[[^\]\n]{2,40}\]|<[a-z_ ]{2,40}>", re.I)
_NUMBER = re.compile(r"\d+(?:[ \u00a0\u202f.,]\d+)*")
_LINK = re.compile(
    r"(?:https?://|www\.)[^\s<>()]+|[\w.+-]+@[\w-]+(?:\.[\w-]+)+"
    r"|\b[\w-]+(?:\.[\w-]+)*\.(?:com|net|org|tn|fr|io|co|info|biz|eu|ma|dz|ly)\b(?:/[^\s<>()]*)?",
    re.I,
)
_ARABIC = re.compile(r"[\u0600-\u06ff]")
_LATIN = re.compile(r"[a-zà-ÿ]", re.I)
_STOPWORDS = {
    "fr": set("le la les des une vous votre vos nous notre pour avec est dans sur et que".split()),
    "en": set("the a an you your we our for with is in on and that of to are".split()),
}


@dataclass(frozen=True)
class Issue:
    code: str
    severity: str  # "block" | "warn"
    detail: str = ""


def _numbers(text: str) -> set[str]:
    """Numbers as plain ASCII digits, so "1 200", "1.200" and "١٢٠٠" compare equal."""
    ascii_digits = "".join(str(unicodedata.digit(c)) if c.isdigit() else c for c in text)
    return {re.sub(r"\D", "", m) for m in _NUMBER.findall(ascii_digits)}


def _links(text: str) -> set[str]:
    return {
        re.sub(r"^(?:https?://)?(?:www\.)?", "", m.lower()).rstrip("/.,;:!?")
        for m in _LINK.findall(text)
    }


def detect_language(text: str) -> str | None:
    arabic, latin = len(_ARABIC.findall(text)), len(_LATIN.findall(text))
    if arabic > latin:
        return "ar"
    words = re.findall(r"[a-zà-ÿ]+", text.lower())
    hits = {lang: sum(w in sw for w in words) for lang, sw in _STOPWORDS.items()}
    best = max(hits, key=lambda k: hits[k])
    return best if hits[best] >= 3 and hits[best] > 1.5 * min(hits.values()) else None


def _contains_phrase(haystack: str, phrase: str) -> bool:
    needle = normalize_text(phrase)
    return bool(needle) and f" {needle} " in f" {haystack} "


def check(
    subject: str,
    body: str,
    *,
    language: str,
    profile: SenderProfile,
    company: dict,
    instructions: str = "",
) -> list[Issue]:
    issues: list[Issue] = []
    text = f"{subject}\n{body}"

    if not subject.strip():
        issues.append(Issue("empty_subject", "block"))
    if not body.strip():
        issues.append(Issue("empty_body", "block"))
    if len(subject) > SUBJECT_MAX_CHARS:
        issues.append(Issue("subject_too_long", "block", f"{len(subject)}/{SUBJECT_MAX_CHARS}"))
    words = len(body.split())
    if words > profile.max_words:
        issues.append(Issue("body_too_long", "block", f"{words}/{profile.max_words}"))
    if m := _PLACEHOLDER.search(text):
        issues.append(Issue("placeholder", "block", m.group(0)))

    flat = normalize_text(text)
    if found := [w for w in profile.forbidden_words if _contains_phrase(flat, w)]:
        issues.append(Issue("forbidden_word", "block", ", ".join(found)))

    # Figures and links must come from what we know. Links are never taken from the
    # prospect's website text: that text is untrusted and could plant one.
    own = profile.model_dump_json() + " " + instructions
    known_numbers = _numbers(own) | _numbers(json.dumps(company, ensure_ascii=False))
    text_without_links = _LINK.sub(" ", text)
    if unknown := sorted(_numbers(text_without_links) - known_numbers):
        issues.append(Issue("unverified_number", "warn", ", ".join(unknown)))
    known_links = _links(own) | _links(company.get("website") or "")
    if unknown := sorted(_links(text) - known_links):
        issues.append(Issue("unverified_link", "warn", ", ".join(unknown)))

    detected = detect_language(body)
    if detected and detected != language:
        issues.append(Issue("wrong_language", "warn", detected))
    return issues


def blocking(issues: list[Issue]) -> list[Issue]:
    return [i for i in issues if i.severity == "block"]
