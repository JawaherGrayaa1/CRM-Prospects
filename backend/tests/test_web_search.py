"""Live web search: queries, engines, which sites are kept, and the merged lead list."""

import uuid

import httpx
import pytest
import respx

from app.core.config import Settings, get_settings
from app.modules.enrichment.website_reader import Found, SiteResult, WebsiteReader
from app.modules.leads.pipeline import Deps, build_lead_list
from app.modules.scoring import rules
from app.modules.sourcing.base import CandidateRecord
from app.modules.sourcing.merge import merge_records
from app.modules.websearch.assess import (
    SiteFacts,
    assess,
    company_name,
    find_governorate,
    is_company_domain,
    looks_like_listing,
)
from app.modules.websearch.providers import (
    BraveProvider,
    SearchHit,
    SearxngProvider,
    WebSearchError,
    get_web_search,
)
from app.modules.websearch.queries import build_queries
from tests.conftest import login

ICP = {
    "name": "Hôtels Sahel",
    "sectors": ["hotels"],
    "governorates": ["TN-51", "TN-52"],
    "sources": ["overture", "osm", "web"],
}
SOUSSE = frozenset({"TN-51"})


# --------------------------------------------------------------------- queries
def test_queries_cover_every_term_before_the_limit():
    icp = {
        "sectors": ["hotels", "restaurants"],
        "keywords": ["thalasso"],
        "governorates": ["TN-51", "TN-52"],
    }
    queries, wanted = build_queries(icp, 3)
    assert wanted == 10 and len(set(build_queries(icp, 100)[0])) == 10
    assert queries == [
        "thalasso Sousse Tunisie site officiel contact",
        "hôtel Monastir Tunisie site officiel contact",
        "restaurant Sousse Tunisie site officiel contact",
    ]


def test_queries_prefer_localities_and_need_a_criterion():
    icp = {"keywords": ["clinique"], "localities": ["Hammamet"], "governorates": ["TN-21"]}
    assert build_queries(icp, 5) == (["clinique Hammamet Tunisie site officiel contact"], 1)
    assert build_queries({"keywords": ["a"]}, 5)[0] == ["a Tunisie site officiel contact"]
    assert build_queries({"governorates": ["TN-21"]}, 5) == ([], 0)


# --------------------------------------------------------------------- engines
def settings(**kw) -> Settings:
    return Settings(_env_file=None, **kw)


@respx.mock
async def test_searxng_results_and_blocked_engines():
    route = respx.get("http://sx/search")
    p = SearxngProvider(settings(web_search_searxng_url="http://sx/"))
    route.respond(
        json={"results": [{"url": "https://a.tn/x", "title": "A", "content": "c"}, {"title": "?"}]}
    )
    assert await p.search("q") == [SearchHit("https://a.tn/x", "A", "c")]
    assert route.calls.last.request.url.params["format"] == "json"
    route.respond(json={"results": [], "unresponsive_engines": [["duckduckgo", "CAPTCHA"]]})
    with pytest.raises(WebSearchError, match="duckduckgo: CAPTCHA"):
        await p.search("q")
    route.respond(json={"results": [], "unresponsive_engines": []})
    assert await p.search("q") == []
    route.respond(403)
    with pytest.raises(WebSearchError) as e:
        await p.search("q")
    assert e.value.fatal
    await p.aclose()


@respx.mock
async def test_brave_sends_its_key():
    route = respx.get("https://api.search.brave.com/res/v1/web/search").respond(
        json={"web": {"results": [{"url": "https://a.tn", "title": "A", "description": "d"}]}}
    )
    p = BraveProvider(settings(brave_api_key="k"))
    assert await p.search("q") == [SearchHit("https://a.tn", "A", "d")]
    assert route.calls.last.request.headers["X-Subscription-Token"] == "k"
    await p.aclose()


def test_engine_choice():
    assert get_web_search(settings(web_search_provider="none")) is None
    assert get_web_search(settings(web_search_provider="brave")) is None  # no key
    assert get_web_search(settings(web_search_provider="brave", brave_api_key="")) is None
    assert get_web_search(settings(web_search_provider="searxng")).name == "searxng"


# ------------------------------------------------------------- which sites are kept
def test_assess_keeps_only_targets():
    def check(**kw):
        base = dict(domain="palm.tn", title="Palm Hôtel", text="Route de la plage, Sousse")
        return assess(ICP, SiteFacts(**{**base, **kw}), {})

    ok = check()
    assert ok.keep and ok.sectors == ["hotels"] and ok.governorate_code == "TN-51"
    assert check(text="Hôtel à Sfax, Sfax").reason == "elsewhere"
    unknown = check(text="Bienvenue")
    assert unknown.keep and unknown.governorate_code is None
    assert check(title="Garage Palm", text="Sousse").reason == "off_target"
    assert check(domain="palm.fr", text="Hôtel à Nice").reason == "not_tunisia"
    assert check(domain="palm.com", text="Tél. +216 73 000 000 Sousse").keep
    assert check(phone_count=40).reason == "directory"
    excluded = assess({**ICP, "exclude_keywords": ["palm"]}, SiteFacts("palm.tn", "Palm Hôtel"), {})
    assert excluded.reason == "excluded"


def test_governorate_from_text():
    towns = {"hammamet": "TN-21", "hammam sousse": "TN-51"}
    assert find_governorate(["Zone touristique, Hammamet"], towns, SOUSSE) == "TN-21"
    assert find_governorate(["", "avenue de Hammam Sousse"], towns, frozenset()) == "TN-51"
    # delivering to a targeted town is not being there
    assert find_governorate(["Sfax Sfax Sfax. Livraison à Sousse"], {}, SOUSSE) == "TN-61"
    assert find_governorate(["Tunis et Sfax"], {}, frozenset()) is None
    # "Tunisia" in Arabic must not read as Tunis; accents survive next to Arabic
    assert find_governorate(["تونس"], {}, frozenset()) is None
    assert find_governorate(["Gabès قابس"], {}, frozenset()) == "TN-81"


def test_directories_are_not_companies():
    assert not is_company_domain("pagesjaunes.com.tn")
    assert not is_company_domain("fr.wikipedia.org")
    assert not is_company_domain("sante.gov.tn")
    assert is_company_domain("hotel-palm.com.tn")


def test_listing_pages_are_recognised():
    for title in (
        "Liste des Cliniques Sfax - Clinique Tunisie",
        "LES 10 MEILLEURS hôtels à Sousse",
        "Top 10 fournisseurs d'emballages",
        "Emballage - Ben Arous Annuaire",
    ):
        assert looks_like_listing(title), title
    for title in ("Hotel Marabout Sousse | Site Officiel", "Contact - Polyclinique Sfax Medina"):
        assert not looks_like_listing(title), title


def test_company_name():
    assert company_name(SiteFacts("palm.tn", "Accueil", site_name="Palm Beach")) == "Palm Beach"
    title = "Réservez votre séjour | Hôtel Palm Beach Sousse"
    assert company_name(SiteFacts("palmbeach.tn", title)) == "Hôtel Palm Beach Sousse"
    assert company_name(SiteFacts("sud-textile.tn", "Accueil")) == "Sud Textile"


def rec(source, sid, name, lat=None, lon=None, **kw):
    kw = {"governorate_code": "TN-51", **kw}
    return CandidateRecord(source, sid, name, name.lower(), lat, lon, **kw)


def test_web_record_joins_the_only_company_of_that_name():
    db = rec("overture", "1", "Hotel Palm", 35.8, 10.6)
    web = rec("web", "palm.tn", "hotel palm", domain="palm.tn")
    (m,) = merge_records([db, web])
    assert m.name == "Hotel Palm" and m.domain == "palm.tn" and m.lat == 35.8

    branch = rec("overture", "2", "Hotel Palm", 35.9, 10.5)
    assert len(merge_records([db, branch, web])) == 3  # which one? do not guess
    elsewhere = rec("web", "palm.tn", "hotel palm", domain="palm.tn", governorate_code="TN-61")
    assert len(merge_records([db, elsewhere])) == 2


def test_keyword_on_website_counts_less_than_in_name():
    def fit(name, text):
        c = rules.CompanyFeatures(
            name, None, frozenset(), None, "", (), (), True, False, frozenset({"web"}), None, text
        )
        r = rules.score(rules.IcpCriteria(keywords=("thalasso",)), c)
        return r.components["fit"], r.reasons

    assert fit("palm thalasso", "")[0] == 0.8
    score, reasons = fit("palm", "centre de thalasso a sousse")
    assert score == 0.6 and "keyword on website: thalasso" in reasons
    assert fit("palm", "hotel")[0] == 0


@respx.mock
async def test_reader_reports_identity_and_visible_text():
    html = """<html><head><title> Palm  Beach </title>
    <script type="application/ld+json">{"@graph":[{"@type":"WebPage","name":"Accueil"},
      {"@type":"Hotel","name":"Hôtel Palm Beach","email":"resa@palm.tn",
       "address":{"streetAddress":"Bd 14 janvier","addressLocality":"Sousse"}}]}</script>
    <script type="application/ld+json">not json</script></head>
    <body><p>Bienvenue</p><script>var hidden = 1</script>
    <footer>4000 Sousse</footer></body></html>"""
    respx.get("https://palm.tn/robots.txt").respond(404)
    respx.get("https://palm.tn/").respond(200, html=html)
    async with httpx.AsyncClient() as c:
        r = await WebsiteReader(c, check_host=False, delay_s=0).read("https://palm.tn/")
    assert (r.title, r.site_name) == ("Palm Beach", "Hôtel Palm Beach")
    assert r.addresses == ["Bd 14 janvier, Sousse"]
    assert "4000 Sousse" in r.text and "hidden" not in r.text


# --------------------------------------------------------------------- end to end
class FakeEngine:
    name = "fake"
    delay_s = 0.0

    def __init__(self, hits=(), error: WebSearchError | None = None):
        self.hits, self.error, self.queries = hits, error, []

    async def search(self, query):
        self.queries.append(query)
        if self.error:
            raise self.error
        return list(self.hits)

    async def aclose(self):
        pass


SITES = {
    "palm.tn": SiteResult(
        "https://palm.tn/",
        True,
        title="Hôtel Palm Beach",
        summary="Hôtel Palm Beach | Hôtel 4 étoiles",
        text="Boulevard de la Corniche, Sousse",
        emails=[Found("contact@palm.tn", "https://palm.tn/contact", "mailto")],
        phones=[Found("+21673111222", "https://palm.tn/contact", "fixed")],
    ),
    # Already in Overture, matched by its domain
    "marhaba.example.tn": SiteResult(
        "https://marhaba.example.tn/", True, title="Hôtel Marhaba", text="Sousse"
    ),
    "garage.tn": SiteResult("https://garage.tn/", True, title="Garage Auto", text="Sousse"),
    "shy.tn": SiteResult("https://shy.tn/", False, blocked_by_robots=True),
}
HITS = [
    SearchHit("https://www.tripadvisor.com/hotels-sousse"),
    SearchHit("https://guide.tn/hotels-sousse", "Liste des hôtels à Sousse"),
    SearchHit("https://guide.tn/"),
    SearchHit("https://palm.tn/chambres?x=1"),
    SearchHit("https://palm.tn/"),
    SearchHit("https://marhaba.example.tn/"),
    SearchHit("https://garage.tn/"),
    SearchHit("https://shy.tn/"),
]


class FakeReader:
    calls: list[str] = []

    async def read(self, url):
        FakeReader.calls.append(url)
        host = url.split("/")[2]
        return SITES.get(host) or SiteResult(url, True, summary="Hôtel")

    async def aclose(self):
        pass


async def run(client, erp_id, engine, **extra):
    FakeReader.calls = []
    auth = await login(client, erp_id)
    h = auth["headers"]
    icp = (await client.post("/api/v1/icps", json={**ICP, **extra}, headers=h)).json()

    async def once():
        r = await client.post("/api/v1/lead-lists", json={"icp_id": icp["id"]}, headers=h)
        ll = r.json()
        await build_lead_list(
            uuid.UUID(auth["tenant_id"]),
            uuid.UUID(ll["id"]),
            deps=Deps(reader_factory=FakeReader, web_search=engine),
        )
        got = (await client.get(f"/api/v1/lead-lists/{ll['id']}", headers=h)).json()
        leads = (await client.get(f"/api/v1/lead-lists/{ll['id']}/leads", headers=h)).json()
        # Not run by a worker here: do not leave the job for the other tests.
        from app.core.db import tenant_session
        from app.models import Job

        async with tenant_session(uuid.UUID(auth["tenant_id"])) as s:
            await s.execute(Job.__table__.delete())
        return got, {x["company"]["name"]: x for x in leads["items"]}

    return once


async def test_web_results_join_the_list(client):
    engine = FakeEngine(HITS)
    once = await run(client, "web-ok", engine)
    got, leads = await once()
    assert got["status"] == "completed"
    web = got["stats"]["web_search"]
    assert web["status"] == "ok" and web["queries"] == 4 and web["sites"] == 4
    assert web["companies"] == 2 and web["emails"] == 1
    assert web["dropped"] == {"off_target": 1, "blocked_by_robots": 1}
    assert got["stats"]["candidates_by_source"]["web"] == 2
    assert got["stats"]["web_only_companies"] == 1
    # Both passes: 4 sites from the web (1 refused), then Kantaoui's from the database
    assert got["stats"]["websites_to_read"] == 1
    assert got["websites"] == {"found": 5, "read": 4, "emails": 1}
    assert "https://palm.tn/" in FakeReader.calls  # homepage, not the deep link

    palm = leads["Hôtel Palm Beach"]
    assert palm["company"]["governorate_code"] == "TN-51"
    assert [r["source"] for r in palm["company"]["source_refs"]] == ["web"]
    email = next(c for c in palm["contacts"] if c["kind"] == "email")
    assert email["value"] == "contact@palm.tn" and email["confidence"] == 75
    assert [(p["source"], p["url"]) for p in email["provenance"]] == [
        ("website", "https://palm.tn/contact")
    ]
    reasons = palm["breakdown"]["reasons"]
    assert "sector match: hotels" in reasons
    assert not any("confirmed by" in r for r in reasons)  # found then read: one source

    marhaba = leads["Hotel Marhaba Sousse"]
    assert {"overture", "osm", "web"} == {r["source"] for r in marhaba["company"]["source_refs"]}

    # A second search reuses the site it read a moment ago
    FakeReader.calls.clear()
    got, again = await once()
    assert got["stats"]["web_search"]["emails"] == 0  # nothing new was read...
    assert got["websites"]["emails"] == 1  # ...but the list does have the email
    assert "https://palm.tn/" not in FakeReader.calls
    assert again["Hôtel Palm Beach"]["company"]["id"] == palm["company"]["id"]


async def test_engine_failure_keeps_database_results(client):
    engine = FakeEngine(error=WebSearchError("searxng: engines unavailable"))
    got, leads = await (await run(client, "web-down", engine))()
    assert got["status"] == "completed" and "Hotel Marhaba Sousse" in leads
    assert got["stats"]["web_search"]["status"] == "failed"
    assert "unavailable" in got["stats"]["web_search"]["error"]


async def test_web_alone_and_not_configured(client, monkeypatch):
    got, leads = await (await run(client, "web-only", FakeEngine(HITS), sources=["web"]))()
    assert got["stats"]["websites_to_read"] == 0
    assert got["websites"] == {"found": 4, "read": 3, "emails": 1}
    assert "Hôtel Palm Beach" in leads and "sources_not_loaded" not in got["stats"]
    monkeypatch.setattr(get_settings(), "web_search_provider", "none")
    got, _ = await (await run(client, "web-off", None))()
    assert got["stats"]["web_search"] == {"status": "not_configured"}


async def test_preview_leaves_out_the_web(client):
    auth = await login(client, "web-preview")
    r = await client.post("/api/v1/icps/preview", json=ICP, headers=auth["headers"])
    assert r.json()["candidates_by_source"] == {"overture": 3, "osm": 2}
