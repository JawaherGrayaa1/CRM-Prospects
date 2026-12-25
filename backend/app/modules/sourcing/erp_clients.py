"""Former clients of the ERP as a prospect source (spec: "clients inactifs").

The ERP gives no activity and usually no address, so a client is matched on its name: it is
kept when the name shows a targeted sector, category or keyword. Its governorate is unknown
and stays empty."""

from __future__ import annotations

from app.modules.erp.client import phones_of
from app.modules.places.text import domain_of, normalize_email, normalize_name, normalize_text
from app.modules.sourcing.base import CandidateRecord, SearchQuery
from app.modules.sourcing.registry import ERP_SOURCE
from app.modules.websearch.assess import has_phrase, sectors_in


def candidates(clients: list[dict], q: SearchQuery) -> list[CandidateRecord]:
    words = [normalize_text(w.replace("_", " ")) for w in (*q.keywords, *q.categories)]
    unwanted = [normalize_text(w) for w in q.exclude_keywords]
    out = []
    for c in clients:
        name = (c.get("name") or "").strip()
        text = normalize_text(name)
        if not normalize_name(name) or any(has_phrase(text, w) for w in unwanted):
            continue
        sectors = sectors_in(text, list(q.sectors))
        targeted = bool(q.sectors or words)
        if targeted and not sectors and not any(has_phrase(text, w) for w in words):
            continue
        email = normalize_email(c.get("email"))
        site = domain_of(c.get("web"))
        out.append(
            CandidateRecord(
                source=ERP_SOURCE,
                source_id=str(c.get("uuid") or c.get("id")),
                name=name,
                name_norm=normalize_name(name),
                lat=None,
                lon=None,
                sectors=sectors,
                domain=site or domain_of(email.partition("@")[2] if email else None),
                websites=[f"https://{site}"] if site else [],
                phones=phones_of(c),
                emails=[email] if email else [],
            )
        )
    return out
