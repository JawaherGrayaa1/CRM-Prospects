"""The real client list of the ERP: paging, tenant, refusals, and what a search does with it.
The rows have the shape of a real answer of GET /api/wind-crm/tiers/contacts."""

import httpx
import pytest
import respx
from pydantic import SecretStr

from app.core.config import get_settings
from app.modules.erp import client as erp
from app.worker import Worker
from tests.conftest import login
from tests.test_lead_list_e2e import _make_list

URL = "https://erp.test/api/wind-crm/tiers/contacts"


def row(n: int, tenant: int = 8749, kind: str = "CLIENT", **fields) -> dict:
    c = {"tenantId": tenant, "id": n, "uuid": f"u-{n}", "name": f"client {n}", "phone": None,
         "alternative_Name": None, "state": "INACTIVE", "email": "", "web": None}  # fmt: skip
    return {"type": kind, "tenantId": tenant, "client": c | fields}


@pytest.fixture(autouse=True)
def settings(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "erp_base_url", "https://erp.test/")
    monkeypatch.setattr(s, "erp_token", SecretStr("secret-token"))
    monkeypatch.setattr(s, "erp_dev_tenant_id", "8749")
    monkeypatch.setattr(s, "crawler_enabled", False)
    erp._cache.clear()
    yield s
    erp._cache.clear()


def serve(page_of) -> respx.Route:
    """The ERP answers each request with the rows of page_of(pageIndex)."""

    def answer(request: httpx.Request) -> httpx.Response:
        rows = page_of(int(request.url.params["pageIndex"]))
        return httpx.Response(200, json={"content": rows})

    return respx.get(URL).mock(side_effect=answer)


def test_keys_from_what_people_type():
    k = erp.customer_keys(
        [
            row(1, name="nissaf", phone="25450898", web="nuova-1")["client"],
            row(2, name="Sté Alpha SARL", phone="71 000 005 / 98000002", web="www.alpha.tn")[
                "client"
            ],
            row(3, name="", phone="00", email="x@gmail.com", alternative_Name="Béta")["client"],
            row(4, name=None, email="contact@gamma.tn")["client"],
            row(5, name=None, tiers_address=[{"mobile": "98 000 009", "email": "a@delta.tn"}])[
                "client"
            ],
        ]
    )
    assert k.names == {"nissaf", "alpha", "beta"}
    assert k.phones == {"+21625450898", "+21671000005", "+21698000002", "+21698000009"}
    assert k.domains == {"alpha.tn", "gamma.tn", "delta.tn"}


@pytest.mark.parametrize(
    "page_of",
    [
        lambda p: [[row(1), row(2)], [row(3)]][p] if p < 2 else [],
        lambda p: [[row(1), row(2)], [row(3)]][max(p, 1) - 1] if p < 3 else [],
        lambda p: [[row(1), row(2)], [row(3)]][min(p, 1)],
    ],
    ids=["first page is 0", "first page is 1", "last page repeated forever"],
)
@respx.mock
async def test_reads_every_page_once(settings, page_of):
    route = serve(page_of)
    clients = await erp.RestErpClient(settings).fetch_clients("8749")
    assert [c["id"] for c in clients] == [1, 2, 3]
    sent = route.calls[0].request
    assert sent.headers["Authorization"] == "Bearer secret-token"
    assert sent.url.params["pageSize"] == "100"


@respx.mock
async def test_only_clients_of_the_tenant(settings):
    serve(lambda p: [row(1), row(2, tenant=1), row(3, kind="SUPPLIER")] if p == 0 else [])
    client = erp.RestErpClient(settings)
    assert [c["id"] for c in await client.fetch_clients("8749")] == [1]
    with pytest.raises(erp.ErpError, match="no client of tenant 5"):
        await client.fetch_clients("5")


@respx.mock
async def test_clients_of_all_tenants_only_when_asked(client, settings, monkeypatch):
    rows = [row(1, phone="73000001", state="ACTIVE", tenant=1), row(2)]
    serve(lambda p: rows if p == 0 else [])
    auth = await login(client, "erp-all")
    ll = await _search(client, auth)
    assert ll["stats"]["excluded_existing_customers"] == 0
    monkeypatch.setattr(settings, "erp_all_tenants", True)
    ll = await _search(client, auth)
    assert ll["stats"]["excluded_existing_customers"] == 1


@pytest.mark.parametrize(
    ("answer", "says"),
    [
        (httpx.Response(401), "WP_ERP_TOKEN"),
        (httpx.Response(302, headers={"Location": "https://erp.test/login"}), "WP_ERP_TOKEN"),
        (httpx.Response(500), "HTTP 500"),
        (httpx.Response(200, text="<html>"), "unexpected answer"),
        (httpx.Response(200, json={"error": "x"}), "unexpected answer"),
        (httpx.ConnectTimeout("slow"), "no answer"),
    ],
)
@respx.mock
async def test_refusals_are_errors(settings, answer, says):
    respx.get(URL).mock(side_effect=[answer])
    with pytest.raises(erp.ErpError, match=says) as e:
        await erp.RestErpClient(settings).fetch_clients("8749")
    assert "secret-token" not in str(e.value)


@respx.mock
async def test_too_many_pages_is_an_error(settings, monkeypatch):
    monkeypatch.setattr(settings, "erp_max_pages", 3)
    serve(lambda p: [row(p)])
    with pytest.raises(erp.ErpError, match="more than 3 pages"):
        await erp.RestErpClient(settings).fetch_clients("8749")


async def _search(client, auth, **extra) -> dict:
    ll = await _make_list(client, auth, **extra)
    while await Worker("erp-test").run_once():
        pass
    r = await client.get(f"/api/v1/lead-lists/{ll['id']}", headers=auth["headers"])
    return r.json()


@respx.mock
async def test_search_leaves_clients_out(client):
    route = serve(lambda p: [row(1, phone="73 000 001")] if p == 0 else [])
    auth = await login(client, "erp-demo")  # a free name stands for tenant 8749
    ll = await _search(client, auth)
    assert ll["status"] == "completed"
    assert ll["stats"]["excluded_existing_customers"] == 1
    r = await client.get(f"/api/v1/lead-lists/{ll['id']}/leads", headers=auth["headers"])
    names = [x["company"]["name"] for x in r.json()["items"]]
    assert names and "Hotel Marhaba Sousse" not in names

    calls = route.call_count
    await _search(client, auth)
    assert route.call_count == calls  # the list is still fresh


@respx.mock
async def test_search_fails_without_the_client_list(client, monkeypatch):
    monkeypatch.setattr("app.modules.jobs.queue.backoff_seconds", lambda attempts: 0)
    respx.get(URL).respond(401)
    ll = await _search(client, await login(client, "erp-refused"))
    assert ll["status"] == "failed" and ll["error"].startswith("ErpError")


@respx.mock
async def test_clients_as_a_source(client):
    rows = [
        row(1, name="Hôtel Marhaba Sousse", phone="73000001", state="ACTIVE"),
        row(2, name="SARL Kanta", phone="98000002"),  # the map knows it is a hotel
        row(3, name="Hotel Ancien Client", phone="25450898", email="contact@ancien.tn"),
        row(4, name="nissaf", phone="25450899", web="nuova-1", state="ACTIVE"),
        row(5, name="Hotel Tunis", tiers_address=[{"city": "Tunis"}]),  # known to be elsewhere
    ]
    serve(lambda p: rows if p == 0 else [])
    auth = await login(client, "erp-source")

    async def found(**extra):
        ll = await _search(client, auth, **extra)
        url = f"/api/v1/lead-lists/{ll['id']}/leads"
        r = await client.get(url, headers=auth["headers"])
        return ll["stats"], {x["company"]["name"]: x for x in r.json()["items"]}

    stats, leads = await found()  # the source is not ticked: no client at all
    assert stats["excluded_existing_customers"] == 2 and "erp" not in stats["candidates_by_source"]
    assert "Residence El Kantaoui" not in leads and "Hotel Ancien Client" not in leads

    stats, leads = await found(sources=["overture", "osm", "erp"])
    assert stats["candidates_by_source"]["erp"] == 3 and stats["excluded_existing_customers"] == 0
    assert stats["erp_clients_not_matched"] == 1 and "nissaf" not in leads
    assert {"Hotel Marhaba Sousse", "Residence El Kantaoui", "Hotel Ancien Client"} <= set(leads)
    contacts = {c["value"]: c for c in leads["Hotel Ancien Client"]["contacts"]}
    assert contacts["+21625450898"]["provenance"][0]["source"] == "erp"
    assert "contact@ancien.tn" in contacts

    _, leads = await found(sources=["erp"], sectors=[], governorates=[], keywords=["issa"])
    assert set(leads) == {"nissaf"}


@respx.mock
async def test_every_client_whatever_the_list_size(client):
    # 60 clients with one filler phone and domain stay 60 clients; the size limit is 50.
    rows = [row(n, phone="71000009", email=f"c{n}@reseller.tn") for n in range(60)]
    serve(lambda p: rows if p == 0 else [])
    auth = await login(client, "erp-every")
    ll = await _search(client, auth, sources=["erp"], sectors=[], governorates=[])
    assert ll["stats"]["leads"] == 60 and ll["stats"]["erp_clients_not_matched"] == 0


async def test_source_without_an_erp_is_reported(client, settings, monkeypatch):
    monkeypatch.setattr(settings, "erp_base_url", "")
    ll = await _search(client, await login(client, "erp-none"), sources=["overture", "erp"])
    assert ll["status"] == "completed" and ll["stats"]["sources_not_loaded"] == ["erp"]
