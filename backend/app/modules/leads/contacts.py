"""Which of a company's contact points to use first."""

from __future__ import annotations

from app.models import ContactPoint

_PREF = {"nominative": 0, "mobile": 0, "generic": 1, "fixed": 1, "personal": 2}


def best_first(cps: list[ContactPoint]) -> list[ContactPoint]:
    return sorted(cps, key=lambda c: (_PREF.get(c.label or "", 3), -c.confidence))


def usable_emails(cps: list[ContactPoint]) -> list[ContactPoint]:
    """Emails we may write to, best first. Invalid ones are never contacted (EF-30)."""
    return best_first([c for c in cps if c.kind == "email" and c.verification != "invalid"])
