"""Polite reader for a company's public website (spec §4.3 ter, EF-AGT-06).

Rules it enforces:
- robots.txt is fetched and obeyed for our user agent; no robots.txt = allowed.
- Only public pages: homepage plus a few contact/legal/about pages linked from it.
  No forms, no logins, no query-string crawling.
- Bounded: a handful of pages per site, response size cap, timeouts, and a pause
  between requests to the same site.
- SSRF-safe: hosts resolving to private, loopback or link-local addresses are refused,
  and redirects are re-checked.
- JavaScript-built sites: when a page's HTML is a near-empty shell, and the fallback is
  enabled (WP_CRAWLER_JS_RENDER), the page is rendered in headless Chromium under the
  same rules (see js_renderer.py) and the rendered HTML is read instead.
Everything extracted keeps the URL it came from (provenance, EF-SRC-19).
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import re
import socket
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx
from selectolax.lexbor import LexborHTMLParser as HTMLParser

from app.core.config import get_settings
from app.core.logging import get_logger
from app.modules.enrichment.js_renderer import JsRenderer, looks_js_built
from app.modules.places.text import normalize_email, normalize_phone

log = get_logger(__name__)

_CONTACT_HINTS = (
    "contact",
    "contactez",
    "nous-contacter",
    "contact-us",
    "mentions",
    "legal",
    "about",
    "a-propos",
    "apropos",
    "qui-sommes",
    "equipe",
    "team",
    "societe",
    "company",
    "imprint",
    "اتصل",
    "من-نحن",
)
_EMAIL_IN_TEXT = re.compile(
    r"[A-Za-z0-9._%+\-]+(?:@|\s?\[at\]\s?|\s?\(at\)\s?)[A-Za-z0-9.\-]+\.[A-Za-z]{2,24}"
)
_MAX_TEXT_PER_PAGE = 8000
_PHONE_IN_TEXT = re.compile(r"(?:\+|00)?\d[\d\s.\-/()]{6,18}\d")


@dataclass
class Found:
    value: str
    url: str
    label: str | None = None


@dataclass
class SiteResult:
    url: str
    ok: bool
    pages: list[str] = field(default_factory=list)
    emails: list[Found] = field(default_factory=list)
    phones: list[Found] = field(default_factory=list)
    summary: str | None = None
    title: str | None = None
    site_name: str | None = None  # the name the site declares for itself
    addresses: list[str] = field(default_factory=list)  # from schema.org data
    text: str = ""  # visible text of the pages read, capped
    error: str | None = None
    blocked_by_robots: bool = False
    rendered_pages: list[str] = field(default_factory=list)  # read via the JS fallback


class UnsafeURL(Exception):
    pass


@dataclass
class Page:
    url: str  # final URL after redirects
    text: str


def _check_public_host(host: str) -> None:
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror as e:
        raise UnsafeURL(f"DNS failure for {host}") from e
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise UnsafeURL(f"{host} resolves to non-public address")


class WebsiteReader:
    def __init__(
        self,
        client: httpx.AsyncClient | None = None,
        *,
        check_host: bool = True,
        delay_s: float = 1.0,
        renderer: JsRenderer | None = None,
    ):
        s = get_settings()
        self._s = s
        self._own_client = client is None
        self._client = client or httpx.AsyncClient(
            headers={"User-Agent": s.crawler_user_agent, "Accept-Language": "fr,en;q=0.8,ar;q=0.6"},
            timeout=s.crawler_timeout_s,
            follow_redirects=False,
        )
        self._check_host = check_host
        self._delay = delay_s
        self._own_renderer = renderer is None and s.crawler_js_render
        if self._own_renderer:
            renderer = JsRenderer(s, check_host=_check_public_host if check_host else None)
        self._renderer = renderer

    async def aclose(self) -> None:
        if self._own_client:
            await self._client.aclose()
        if self._own_renderer and self._renderer is not None:
            await self._renderer.aclose()

    async def _maybe_render(self, page: Page, result: SiteResult) -> Page:
        """Swap in the browser-rendered HTML when the plain HTML is a JS shell."""
        r = self._renderer
        if r is None or r.unavailable:
            return page
        if not looks_js_built(page.text, self._s.crawler_js_min_text_chars):
            return page
        await asyncio.sleep(self._delay)  # the render fetches the page again
        rendered = await r.render(page.url)
        if rendered is None:
            return page
        result.rendered_pages.append(page.url)
        return Page(url=rendered[0], text=rendered[1])

    async def _get(self, url: str, max_redirects: int = 4) -> Page | None:
        for _ in range(max_redirects + 1):
            parts = urlsplit(url)
            if parts.scheme not in ("http", "https") or not parts.hostname:
                raise UnsafeURL(url)
            if self._check_host:
                await asyncio.to_thread(_check_public_host, parts.hostname)
            async with self._client.stream("GET", url) as resp:
                if resp.is_redirect:
                    url = urljoin(url, resp.headers.get("location", ""))
                    continue
                ctype = resp.headers.get("content-type", "")
                if resp.status_code != 200 or ("html" not in ctype and "text" not in ctype):
                    return None
                body = bytearray()
                async for chunk in resp.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > self._s.crawler_max_bytes:
                        break
                enc = resp.charset_encoding or "utf-8"
                return Page(url=url, text=bytes(body).decode(enc, errors="replace"))
        return None

    async def _robots(self, base: str) -> RobotFileParser:
        rp = RobotFileParser()
        try:
            resp = await self._get(urljoin(base, "/robots.txt"))
            rp.parse(resp.text.splitlines() if resp is not None else [])
        except (httpx.HTTPError, UnsafeURL):
            rp.parse([])
        return rp

    async def read(self, url: str) -> SiteResult:
        result = SiteResult(url=url, ok=False)
        try:
            base = f"{urlsplit(url).scheme}://{urlsplit(url).netloc}/"
            robots = await self._robots(base)
            ua = self._s.crawler_user_agent
            if not robots.can_fetch(ua, url):
                result.blocked_by_robots = True
                result.error = "robots.txt disallows"
                return result
            home = await self._get(url)
            if home is None:
                result.error = "homepage not readable"
                return result
            if robots.can_fetch(ua, home.url):
                home = await self._maybe_render(home, result)
            final_home = home.url
            queue = [final_home]
            seen: set[str] = set()
            tree = HTMLParser(home.text)
            _identity(tree, result)
            result.summary = _summary(tree)
            for link in _contact_links(tree, final_home):
                if link not in queue:
                    queue.append(link)
            for page_url in queue[: self._s.crawler_max_pages_per_site]:
                if page_url in seen or not robots.can_fetch(ua, page_url):
                    continue
                seen.add(page_url)
                if page_url == final_home:
                    resp = home
                else:
                    resp = await self._fetch_page(page_url)
                    if resp is not None:
                        resp = await self._maybe_render(resp, result)
                if resp is None:
                    continue
                result.pages.append(page_url)
                _extract(HTMLParser(resp.text), resp.text, page_url, result)
            result.ok = True
        except (httpx.HTTPError, UnsafeURL) as e:
            result.error = f"{type(e).__name__}: {e}"[:300]
        except Exception as e:  # a malformed site must never break the batch
            log.warning("website_reader.unexpected", url=url, error=repr(e))
            result.error = f"unexpected: {type(e).__name__}"
        return result

    async def _fetch_page(self, url: str) -> Page | None:
        await asyncio.sleep(self._delay)  # politeness between pages of one site
        try:
            return await self._get(url)
        except (httpx.HTTPError, UnsafeURL):
            return None


def _summary(tree: HTMLParser) -> str | None:
    parts = []
    t = tree.css_first("title")
    if t and t.text(strip=True):
        parts.append(t.text(strip=True))
    for sel in ('meta[name="description"]', 'meta[property="og:description"]'):
        m = tree.css_first(sel)
        if m and m.attributes.get("content"):
            parts.append(m.attributes["content"].strip())
            break
    body = tree.body
    if body is not None:
        for n in body.css("script, style, noscript, svg, nav, footer"):
            n.decompose()
        text = re.sub(r"\s+", " ", body.text(separator=" ")).strip()
        parts.append(text[:1500])
    s = " | ".join(p for p in parts if p)
    return s[:2000] or None


def _json_ld(tree: HTMLParser) -> list[dict]:
    """schema.org objects embedded in the page, one level of nesting flattened."""
    out: list[dict] = []
    for n in tree.css('script[type="application/ld+json"]')[:10]:
        try:
            data = json.loads(n.text() or "")
        except (ValueError, RecursionError):
            continue
        for item in data if isinstance(data, list) else [data]:
            if not isinstance(item, dict):
                continue
            graph = item.get("@graph")
            out.extend(x for x in (graph if isinstance(graph, list) else [item]) if type(x) is dict)
    return out


def _identity(tree: HTMLParser, result: SiteResult) -> None:
    """What the homepage declares about itself: title, name, postal address."""
    t = tree.css_first("title")
    result.title = re.sub(r"\s+", " ", t.text()).strip()[:300] if t else None
    for item in _json_ld(tree):
        kinds = item.get("@type")
        kinds = kinds if isinstance(kinds, list) else [kinds]
        address = item.get("address")
        name = item.get("name")
        # Businesses have an address or call themselves an organisation; pages do not.
        if isinstance(name, str) and (address or "Organization" in kinds):
            result.site_name = result.site_name or name.strip()[:200] or None
        for a in address if isinstance(address, list) else [address]:
            if isinstance(a, dict):
                keys = ("streetAddress", "postalCode", "addressLocality", "addressRegion")
                a = ", ".join(str(a[k]) for k in keys if isinstance(a.get(k), str | int))
            if isinstance(a, str) and a.strip() and len(result.addresses) < 5:
                result.addresses.append(a.strip()[:300])
    if not result.site_name:
        m = tree.css_first('meta[property="og:site_name"]')
        result.site_name = ((m.attributes.get("content") if m else "") or "").strip()[:200] or None


def _contact_links(tree: HTMLParser, base: str) -> list[str]:
    host = urlsplit(base).hostname
    out = []
    for a in tree.css("a[href]"):
        href = a.attributes.get("href") or ""
        if href.startswith(("mailto:", "tel:", "javascript:", "#")):
            continue
        u = urljoin(base, href).split("#")[0]
        p = urlsplit(u)
        if p.hostname != host or p.query:
            continue
        hay = (p.path + " " + (a.text(strip=True) or "")).lower()
        if any(h in hay for h in _CONTACT_HINTS) and u not in out:
            out.append(u)
    return out[:6]


def _extract(tree: HTMLParser, raw: str, url: str, result: SiteResult) -> None:
    emails = {f.value for f in result.emails}
    phones = {f.value for f in result.phones}
    for a in tree.css('a[href^="mailto:"]'):
        e = normalize_email(a.attributes.get("href"))
        if e and e not in emails:
            emails.add(e)
            result.emails.append(Found(e, url, "mailto"))
    for a in tree.css('a[href^="tel:"]'):
        n = normalize_phone((a.attributes.get("href") or "")[4:])
        if n and n[0] not in phones:
            phones.add(n[0])
            result.phones.append(Found(n[0], url, n[1]))
    text = tree.body.text(separator=" ") if tree.body else raw
    for m in _EMAIL_IN_TEXT.findall(text):
        e = normalize_email(re.sub(r"\s?[\[(]at[\])]\s?", "@", m))
        if e and e not in emails:
            emails.add(e)
            result.emails.append(Found(e, url, "text"))
    for m in _PHONE_IN_TEXT.findall(text):
        digits = re.sub(r"\D", "", m)
        if len(digits) < 8 or len(digits) > 15:
            continue
        n = normalize_phone(m)
        if n and n[0] not in phones:
            phones.add(n[0])
            result.phones.append(Found(n[0], url, n[1]))
    # Last, because it alters the tree: the text a visitor sees, without scripts.
    for n in tree.css("script, style, noscript, template"):
        n.decompose()
    if tree.body:
        visible = re.sub(r"\s+", " ", tree.body.text(separator=" ")).strip()
        result.text += visible[:_MAX_TEXT_PER_PAGE] + " "
