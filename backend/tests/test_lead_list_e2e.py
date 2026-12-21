"""End to end: ICP -> lead list job -> merged, enriched, scored, ranked leads -> review
-> CSV export, through the public API, with the network (websites, LLM) faked."""

import csv
import io
import uuid

from app.core.config import get_settings
from app.modules.enrichment.website_reader import Found, SiteResult
from app.modules.leads.pipeline import Deps, build_lead_list
from app.modules.scoring.llm import LLMResult
from app.worker import Worker
from tests.conftest import login

ICP = {
    "name": "Hôtels Sousse",
    "description": "Hôtels du Sahel pour un logiciel de réservation",
    "sectors": ["hotels"],
    "governorates": ["TN-51", "TN-52"],
}


class FakeReader:
    calls: list[str] = []

    async def read(self, url):
        FakeReader.calls.append(url)
        return SiteResult(
            url=url,
            ok=True,
            pages=[url],
            emails=[Found("direction@kantaoui.example.tn", url + "contact")],
            phones=[Found("+21698000002", url + "contact", "mobile")],
            summary="Résidence hôtelière 4 étoiles à Port El Kantaoui",
        )

    async def aclose(self):
        pass


class FakeLLM:
    name = "fake"

    async def complete_json(self, system, user, schema, schema_name):
        assert "untrusted" in system
        score = 90 if "Kantaoui" in user else 40
        return LLMResult({"score": score, "reason": "Hôtel dans la zone cible."}, "fake-1", 10, 5)


async def _make_list(client, auth, **extra):
    icp = (await client.post("/api/v1/icps", json={**ICP, **extra}, headers=auth["headers"])).json()
    r = await client.post(
        "/api/v1/lead-lists", json={"icp_id": icp["id"], "max_leads": 50}, headers=auth["headers"]
    )
    assert r.status_code == 202, r.text
    return r.json()


async def test_full_flow(client):
    auth = await login(client, "e2e-hotels")
    preview = await client.post("/api/v1/icps/preview", json=ICP, headers=auth["headers"])
    assert preview.json()["candidates_by_source"] == {"overture": 3, "osm": 2}

    ll = await _make_list(client, auth)
    assert ll["status"] == "queued" and ll["job"]["status"] == "queued"

    stats = await build_lead_list(
        uuid.UUID(auth["tenant_id"]),
        uuid.UUID(ll["id"]),
        deps=Deps(llm=FakeLLM(), reader_factory=FakeReader),
    )
    assert stats["candidates"] == 5
    assert "sources_not_loaded" not in stats
    assert stats["merged_companies"] == 4  # Marhaba (overture) + Marhaba (osm) merged
    assert stats["ai_scored"] == 4
    assert FakeReader.calls == ["https://kantaoui.example.tn"]  # only site lacking an email

    page = (
        await client.get(f"/api/v1/lead-lists/{ll['id']}/leads", headers=auth["headers"])
    ).json()
    items = page["items"]
    assert page["total"] == 4
    assert [i["rank"] for i in items] == [1, 2, 3, 4]
    assert [i["score"] for i in items] == sorted((i["score"] for i in items), reverse=True)
    assert items[0]["company"]["name"] == "Residence El Kantaoui"  # AI + enriched contacts
    top = items[0]
    assert top["ai_score"] == 90 and top["ai_reason"]
    email = next(c for c in top["contacts"] if c["kind"] == "email")
    assert email["provenance"][0]["source"] == "website"
    assert email["provenance"][0]["url"].endswith("contact")
    marhaba = next(i for i in items if "Marhaba" in i["company"]["name"])
    assert {r["source"] for r in marhaba["company"]["source_refs"]} == {"overture", "osm"}
    names = [i["company"]["name"] for i in items]
    assert "Cafe Sousse" not in names and "Hotel Tunis Centre" not in names

    # review
    r = await client.patch(
        f"/api/v1/leads/{top['id']}", json={"status": "validated"}, headers=auth["headers"]
    )
    assert r.json()["status"] == "validated" and r.json()["reviewed_by"]
    r = await client.post(
        f"/api/v1/lead-lists/{ll['id']}/leads/bulk-status",
        json={"status": "rejected", "min_score": 0},
        headers=auth["headers"],
    )
    assert r.json()["updated"] == 3  # only the ones still to_validate
    got = (await client.get(f"/api/v1/lead-lists/{ll['id']}", headers=auth["headers"])).json()
    assert got["counts"] == {"validated": 1, "rejected": 3}

    # export
    r = await client.get(
        f"/api/v1/lead-lists/{ll['id']}/export.csv?status=validated", headers=auth["headers"]
    )
    rows = list(csv.DictReader(io.StringIO(r.text.lstrip("﻿"))))
    assert len(rows) == 1 and rows[0]["company"] == "Residence El Kantaoui"
    assert rows[0]["best_email"] == "direction@kantaoui.example.tn"

    # re-running the same list is idempotent (no duplicate leads)
    await build_lead_list(
        uuid.UUID(auth["tenant_id"]),
        uuid.UUID(ll["id"]),
        deps=Deps(llm=FakeLLM(), reader_factory=FakeReader),
    )
    page = (
        await client.get(f"/api/v1/lead-lists/{ll['id']}/leads", headers=auth["headers"])
    ).json()
    assert page["total"] == 4


async def test_worker_runs_job_rules_only_and_require_contact(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "crawler_enabled", False)
    auth = await login(client, "e2e-worker")
    ll = await _make_list(client, auth, require_contact=True, min_score=10)
    w = Worker("test-worker")
    while await w.run_once():
        pass
    got = (await client.get(f"/api/v1/lead-lists/{ll['id']}", headers=auth["headers"])).json()
    assert got["status"] == "completed", got
    assert got["job"]["status"] == "succeeded"
    assert got["stats"]["ai_status"] == "not_configured"
    assert got["stats"]["excluded_no_contact"] == 1  # "Hotel Without Contact"
    leads = (
        await client.get(f"/api/v1/lead-lists/{ll['id']}/leads", headers=auth["headers"])
    ).json()["items"]
    assert all(lead["ai_score"] is None for lead in leads)
    assert all(lead["breakdown"]["reasons"] for lead in leads)


async def test_cancel_before_run(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "crawler_enabled", False)
    auth = await login(client, "e2e-cancel")
    ll = await _make_list(client, auth)
    r = await client.post(f"/api/v1/lead-lists/{ll['id']}/cancel", headers=auth["headers"])
    assert r.json()["status"] == "cancelled" and r.json()["job"]["status"] == "cancelled"
    assert await Worker("w").run_once() is False  # nothing left to claim


async def test_reports_sources_with_no_reference_data(client, monkeypatch):
    """An empty places table must read as "not loaded", not as "nothing matches"."""
    from app.modules.sourcing import registry
    from app.modules.sourcing.places_connector import PlacesTableConnector

    monkeypatch.setattr(get_settings(), "crawler_enabled", False)
    monkeypatch.setitem(registry._CONNECTORS, "empty", PlacesTableConnector("empty", 0.5))
    auth = await login(client, "e2e-not-loaded")
    ll = await _make_list(client, auth, sources=["overture", "empty"])
    stats = await build_lead_list(
        uuid.UUID(auth["tenant_id"]),
        uuid.UUID(ll["id"]),
        deps=Deps(llm=FakeLLM(), reader_factory=FakeReader),
    )
    assert stats["candidates_by_source"] == {"overture": 3, "empty": 0}
    assert stats["sources_not_loaded"] == ["empty"]
    got = (await client.get(f"/api/v1/lead-lists/{ll['id']}", headers=auth["headers"])).json()
    assert got["stats"]["sources_not_loaded"] == ["empty"]
