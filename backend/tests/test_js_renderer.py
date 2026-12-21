"""JavaScript fallback: detection heuristic, wiring into the website reader, and real
headless-Chromium renders against a local test server (skipped when Chromium is missing;
install it with `uv run playwright install --only-shell chromium`)."""

import http.server
import json
import threading

import httpx
import pytest
import respx

from app.core.config import get_settings
from app.modules.enrichment.js_renderer import JsRenderer, looks_js_built
from app.modules.enrichment.website_reader import WebsiteReader

SPA_SHELL = """<html><head><title>Acme</title></head>
<body><div id="root"></div><script src="/static/app.js"></script></body></html>"""
STATIC_RICH = (
    "<html><body><h1>Acme Industries</h1><p>"
    + "Fabricant d'emballages carton à Sfax depuis 1998. " * 10
    + '</p><a href="/contact">Contact</a></body></html>'
)
RENDERED = """<html><body><div id="root"><h1>Acme</h1>
<p>Écrivez-nous : hello@acme.tn – Tél +216 74 000 222</p></div></body></html>"""


# ------------------------------------------------------------------ detection heuristic
def test_detects_spa_shells():
    assert looks_js_built(SPA_SHELL, 200)
    assert looks_js_built('<html><body><div id="__next"></div></body></html>', 200)
    assert looks_js_built(
        "<html><body><noscript>Veuillez activer JavaScript</noscript></body></html>", 200
    )


def test_leaves_normal_pages_alone():
    assert not looks_js_built(STATIC_RICH, 200)
    # small but static: nothing a browser would add
    assert not looks_js_built("<html><body><p>Acme, Sfax.</p></body></html>", 200)
    # a long page that also has scripts is not a shell
    assert not looks_js_built(STATIC_RICH.replace("</body>", "<script></script></body>"), 200)


# ------------------------------------------------------------- wiring with a fake renderer
class FakeRenderer:
    unavailable = False

    def __init__(self, html: str | None):
        self.html = html
        self.calls: list[str] = []

    async def render(self, url):
        self.calls.append(url)
        return None if self.html is None else (url, self.html)

    async def aclose(self):
        pass


@respx.mock
async def test_reader_renders_js_shell_and_extracts_from_it():
    respx.get("https://spa.tn/robots.txt").respond(404)
    respx.get("https://spa.tn/").respond(200, html=SPA_SHELL)
    fake = FakeRenderer(RENDERED)
    async with httpx.AsyncClient() as c:
        res = await WebsiteReader(c, check_host=False, delay_s=0, renderer=fake).read(
            "https://spa.tn/"
        )
    assert res.ok
    assert fake.calls == ["https://spa.tn/"]
    assert res.rendered_pages == ["https://spa.tn/"]
    assert {f.value for f in res.emails} == {"hello@acme.tn"}
    assert {f.value for f in res.phones} == {"+21674000222"}
    assert res.emails[0].url == "https://spa.tn/"  # provenance unchanged


@respx.mock
async def test_reader_skips_browser_for_normal_pages():
    respx.get("https://plain.tn/robots.txt").respond(404)
    respx.get("https://plain.tn/").respond(200, html=STATIC_RICH)
    respx.get("https://plain.tn/contact").respond(200, html="<p>mail: info@plain.tn</p>" * 20)
    fake = FakeRenderer(RENDERED)
    async with httpx.AsyncClient() as c:
        res = await WebsiteReader(c, check_host=False, delay_s=0, renderer=fake).read(
            "https://plain.tn/"
        )
    assert res.ok and fake.calls == [] and res.rendered_pages == []
    assert {f.value for f in res.emails} == {"info@plain.tn"}


@respx.mock
async def test_reader_keeps_plain_html_when_render_fails():
    respx.get("https://broken.tn/robots.txt").respond(404)
    respx.get("https://broken.tn/").respond(200, html=SPA_SHELL)
    fake = FakeRenderer(None)
    async with httpx.AsyncClient() as c:
        res = await WebsiteReader(c, check_host=False, delay_s=0, renderer=fake).read(
            "https://broken.tn/"
        )
    assert res.ok and fake.calls and res.rendered_pages == [] and res.emails == []


@respx.mock
async def test_reader_does_not_render_robots_disallowed_page():
    respx.get("https://half.tn/robots.txt").respond(200, text="User-agent: *\nDisallow: /app")
    respx.get("https://half.tn/").respond(302, headers={"location": "https://half.tn/app"})
    respx.get("https://half.tn/app").respond(200, html=SPA_SHELL)
    fake = FakeRenderer(RENDERED)
    async with httpx.AsyncClient() as c:
        await WebsiteReader(c, check_host=False, delay_s=0, renderer=fake).read("https://half.tn/")
    assert fake.calls == []


def test_fallback_is_off_unless_enabled():
    assert get_settings().crawler_js_render is False  # tests and plain installs
    assert WebsiteReader(check_host=False)._renderer is None


# ------------------------------------------------------------------ real Chromium renders
SPA_PAGE = """<html><head><title>Acme</title></head><body><div id="root"></div>
<img src="/logo.png">
<script>
fetch('/api/contact').then(r => r.json()).then(d => {
  document.getElementById('root').innerHTML =
    '<h1>Acme</h1><a href="mailto:' + d.email + '">' + d.email + '</a>';
});
fetch('/api/leak').catch(() => {});
fetch('http://127.0.0.2:PORT/secret').catch(() => {});
</script></body></html>"""


class _Handler(http.server.BaseHTTPRequestHandler):
    seen: list[tuple[str, str]] = []

    def do_GET(self):  # noqa: N802
        host = (self.headers.get("Host") or "").split(":")[0]
        self.seen.append((host, self.path))
        port = self.server.server_address[1]
        if self.path == "/":
            body, ctype = SPA_PAGE.replace("PORT", str(port)).encode(), "text/html"
        elif self.path == "/api/contact":
            body, ctype = json.dumps({"email": "sales@acme.tn"}).encode(), "application/json"
        elif self.path == "/api/leak":  # redirect to a "private" host: must not be followed
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.2:{port}/secret")
            self.end_headers()
            return
        else:
            body, ctype = b"secret", "text/plain"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


@pytest.fixture
def site():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = srv.server_address[1]
    # the same server on 127.0.0.2 stands in for an internal host the browser must not reach
    internal = http.server.ThreadingHTTPServer(("127.0.0.2", port), _Handler)
    _Handler.seen = []
    for s in (srv, internal):
        threading.Thread(target=s.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{port}/", _Handler.seen
    srv.shutdown()
    internal.shutdown()


def _block_127_0_0_2(host: str) -> None:
    if host == "127.0.0.2":
        raise ValueError("non-public")


@pytest.fixture
async def renderer():
    s = get_settings().model_copy(update={"crawler_js_render": True, "crawler_js_timeout_s": 15})
    r = JsRenderer(s, check_host=_block_127_0_0_2)
    try:
        await r._get_browser()
    except Exception:
        pytest.skip("Chromium not installed (playwright install --only-shell chromium)")
    yield r
    await r.aclose()


async def test_chromium_renders_spa_and_keeps_ssrf_rules(site, renderer):
    url, seen = site
    out = await renderer.render(url)
    assert out is not None
    final, html = out
    assert final == url
    assert "sales@acme.tn" in html  # filled in by the page's own fetch()
    paths = {p for _, p in seen}
    assert "/api/contact" in paths
    assert "/logo.png" not in paths  # images are never fetched
    # neither the direct call nor the redirect reached the blocked host
    assert all(h != "127.0.0.2" for h, _ in seen)
    assert "/secret" not in paths


async def test_reader_end_to_end_with_chromium(site, renderer):
    url, _ = site
    async with httpx.AsyncClient() as c:
        res = await WebsiteReader(c, check_host=False, delay_s=0, renderer=renderer).read(url)
    assert res.ok and res.rendered_pages == [url]
    assert {f.value for f in res.emails} == {"sales@acme.tn"}
