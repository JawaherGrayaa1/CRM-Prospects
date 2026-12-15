import httpx
import pytest
import respx

from app.modules.enrichment.website_reader import UnsafeURL, WebsiteReader, _check_public_host

HOME = """<html><head><title>Acme Industries</title>
<meta name="description" content="Fabricant d'emballages à Sfax"></head>
<body><nav>menu</nav><p>Bienvenue chez Acme.</p>
<a href="/contact">Contactez-nous</a><a href="/blog?id=3">Blog</a>
<a href="https://facebook.com/acme">fb</a></body></html>"""
CONTACT = """<html><body>
<a href="mailto:sami.benali@acme.tn">Sami</a>
<p>Email: contact [at] acme.tn – Tél : +216 74 000 111, GSM 98 123 456</p>
<a href="tel:+21674000111">call</a></body></html>"""


def reader(client):
    return WebsiteReader(client, check_host=False, delay_s=0)


@respx.mock
async def test_reads_home_and_contact_pages():
    respx.get("https://acme.tn/robots.txt").respond(200, text="User-agent: *\nDisallow: /admin")
    respx.get("https://acme.tn/").respond(200, html=HOME)
    respx.get("https://acme.tn/contact").respond(200, html=CONTACT)
    async with httpx.AsyncClient() as c:
        res = await reader(c).read("https://acme.tn/")
    assert res.ok
    assert res.pages == ["https://acme.tn/", "https://acme.tn/contact"]
    emails = {f.value for f in res.emails}
    assert emails == {"sami.benali@acme.tn", "contact@acme.tn"}
    phones = {(f.value, f.label) for f in res.phones}
    assert ("+21674000111", "fixed") in phones
    assert ("+21698123456", "mobile") in phones
    assert all(f.url == "https://acme.tn/contact" for f in res.emails)  # provenance
    assert "emballages" in res.summary


@respx.mock
async def test_respects_robots_disallow():
    respx.get("https://shy.tn/robots.txt").respond(200, text="User-agent: *\nDisallow: /")
    home = respx.get("https://shy.tn/").respond(200, html=HOME)
    async with httpx.AsyncClient() as c:
        res = await reader(c).read("https://shy.tn/")
    assert res.blocked_by_robots and not res.ok
    assert not home.called


@respx.mock
async def test_follows_redirect_and_survives_errors():
    respx.get("http://old.tn/robots.txt").respond(404)
    respx.get("http://old.tn/").respond(301, headers={"location": "https://new.tn/"})
    respx.get("https://new.tn/").respond(500)
    async with httpx.AsyncClient() as c:
        res = await reader(c).read("http://old.tn/")
    assert not res.ok and res.error


def test_ssrf_guard_blocks_private_hosts():
    with pytest.raises(UnsafeURL):
        _check_public_host("localhost")
