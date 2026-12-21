"""Headless-browser fallback for JavaScript-built websites (Playwright + Chromium).

The plain HTTP reader (httpx + selectolax) stays the primary path. Some sites (React,
Vue, Wix, ...) send an almost empty HTML shell and build the page in the browser; for
those, and only those, the page is rendered here and the resulting HTML is handed back to
the same extraction code.

Safety, matching the plain reader:
- Chromium's own networking is switched off (no DNS, and a dead proxy), so the browser
  cannot reach anything by itself. Every request it makes is intercepted and performed from
  Python through Playwright's request API, one redirect hop at a time, and each hop's
  host goes through the same public-address check as the plain reader (SSRF).
- Only GET requests for the page itself, its scripts and its data calls (xhr/fetch) are
  allowed. Images, media, fonts, CSS, iframes, websockets, service workers, downloads,
  form posts and JS navigation to other pages are refused.
- Bounded: a cap on sub-requests per page, on bytes per response and per page, an overall
  timeout, and a small number of pages rendered at once.
robots.txt and the pause between pages of one site are applied by the caller
(WebsiteReader), which only asks for pages it was already allowed to read.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable
from typing import Any
from urllib.parse import urljoin, urlsplit

from selectolax.lexbor import LexborHTMLParser as HTMLParser

from app.core.config import Settings, get_settings
from app.core.logging import get_logger

log = get_logger(__name__)

_ALLOWED_TYPES = {"document", "script", "xhr", "fetch"}
_DROP_HEADERS = {"content-encoding", "content-length", "transfer-encoding", "set-cookie"}
_MOUNT_IDS = {"root", "app", "__next", "__nuxt", "___gatsby", "svelte", "q-app"}
_NOSCRIPT_HINT = re.compile(r"javascript|activer|enable|activez", re.I)
_MAX_HOPS = 4


def visible_text_len(html: str) -> int:
    tree = HTMLParser(html)
    body = tree.body
    if body is None:
        return 0
    for n in body.css("script, style, noscript, template, svg"):
        n.decompose()
    return len(re.sub(r"\s+", " ", body.text(separator=" ")).strip())


def looks_js_built(html: str, min_text_chars: int) -> bool:
    """True when the HTML is a near-empty shell that a script fills in.

    Needs both: little visible text, and a sign of client-side rendering (a script, an
    SPA mount point, or a <noscript> asking for JavaScript). A small static page with no
    scripts is just a small page; rendering it would find nothing more.
    """
    if visible_text_len(html) >= min_text_chars:
        return False
    tree = HTMLParser(html)
    if tree.css_first("script") is not None:
        return True
    for n in tree.css("[id]"):
        if (n.attributes.get("id") or "").lower() in _MOUNT_IDS:
            return True
    return any(_NOSCRIPT_HINT.search(n.text() or "") for n in tree.css("noscript"))


class RenderUnavailable(Exception):
    pass


class JsRenderer:
    """One shared headless Chromium, started on first use and closed with ``aclose``."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        check_host: Callable[[str], None] | None = None,
    ):
        self._s = settings or get_settings()
        self._check_host = check_host  # raises on a non-public host; None = no check (tests)
        self._sem = asyncio.Semaphore(max(1, self._s.crawler_js_concurrency))
        self._lock = asyncio.Lock()
        self._pw: Any = None
        self._browser: Any = None
        self.unavailable = False
        self.rendered = 0

    async def _get_browser(self) -> Any:
        if self.unavailable:
            raise RenderUnavailable
        async with self._lock:
            if self._browser is None:
                try:
                    from playwright.async_api import async_playwright

                    self._pw = await async_playwright().start()
                    self._browser = await self._pw.chromium.launch(
                        headless=True,
                        executable_path=self._s.crawler_js_chromium_path or None,
                        args=[
                            # The browser reaches nothing by itself (no DNS, IP literals
                            # included, and a dead proxy as a second lock); every request
                            # goes through the route handler below. See module docstring.
                            "--host-resolver-rules=MAP * ~NOTFOUND",
                            "--proxy-server=http://0.0.0.0:9",
                            "--proxy-bypass-list=<-loopback>",
                            "--disable-dev-shm-usage",
                            "--disable-background-networking",
                            "--disable-component-update",
                            "--disable-sync",
                            "--no-first-run",
                        ],
                    )
                except Exception as e:  # missing package or Chromium: fall back for good
                    self.unavailable = True
                    log.warning("js_renderer.unavailable", error=repr(e)[:300])
                    await self._stop()
                    raise RenderUnavailable from e
            return self._browser

    async def render(self, url: str) -> tuple[str, str] | None:
        """Render ``url``; returns (final_url, html) or None if it could not be rendered."""
        try:
            browser = await self._get_browser()
        except RenderUnavailable:
            return None
        async with self._sem:
            try:
                async with asyncio.timeout(self._s.crawler_js_timeout_s):
                    return await self._render(browser, url)
            except Exception as e:  # timeouts, crashes, blocked page: keep the plain HTML
                log.info("js_renderer.failed", url=url, error=repr(e)[:300])
                return None

    async def _render(self, browser: Any, url: str) -> tuple[str, str] | None:
        s = self._s
        per_response = s.crawler_max_bytes * 4  # JS bundles are often bigger than pages
        budget = {"requests": 0, "bytes": 0, "navigations": 0}
        total_bytes = s.crawler_max_bytes * 10
        checked: dict[str, bool] = {}
        timeout_ms = s.crawler_js_timeout_s * 1000

        ctx = await browser.new_context(
            user_agent=s.crawler_user_agent,
            locale="fr-FR",
            extra_http_headers={"Accept-Language": "fr,en;q=0.8,ar;q=0.6"},
            service_workers="block",
            accept_downloads=False,
            java_script_enabled=True,
        )
        try:
            page = await ctx.new_page()

            async def is_public(host: str) -> bool:
                if self._check_host is None:
                    return True
                if host not in checked:
                    try:
                        await asyncio.to_thread(self._check_host, host)
                        checked[host] = True
                    except Exception:
                        checked[host] = False
                        log.info("js_renderer.blocked_host", url=url, host=host)
                return checked[host]

            async def handle(route: Any) -> None:
                req = route.request
                try:
                    if req.method not in ("GET", "HEAD") or req.resource_type not in _ALLOWED_TYPES:
                        return await route.abort()
                    if req.resource_type == "document":
                        # Only the one page we were asked for: no iframes, no JS redirects.
                        if req.frame != page.main_frame or budget["navigations"] >= 1:
                            return await route.abort()
                        budget["navigations"] += 1
                    budget["requests"] += 1
                    if budget["requests"] > s.crawler_js_max_requests:
                        return await route.abort()
                    target = req.url
                    for _ in range(_MAX_HOPS + 1):
                        parts = urlsplit(target)
                        if parts.scheme not in ("http", "https") or not parts.hostname:
                            return await route.abort()
                        if not await is_public(parts.hostname):
                            return await route.abort("addressunreachable")
                        resp = await ctx.request.fetch(
                            target,
                            method=req.method,
                            headers={k: v for k, v in req.headers.items() if k.lower() != "cookie"},
                            max_redirects=0,
                            timeout=timeout_ms,
                            fail_on_status_code=False,
                        )
                        location = resp.headers.get("location")
                        if 300 <= resp.status < 400 and location:
                            target = urljoin(target, location)
                            await resp.dispose()
                            continue
                        declared = int(resp.headers.get("content-length") or 0)
                        if declared > per_response:
                            await resp.dispose()
                            return await route.abort()
                        body = await resp.body()
                        await resp.dispose()
                        budget["bytes"] += len(body)
                        if len(body) > per_response or budget["bytes"] > total_bytes:
                            return await route.abort()
                        headers = {
                            k: v for k, v in resp.headers.items() if k.lower() not in _DROP_HEADERS
                        }
                        return await route.fulfill(status=resp.status, headers=headers, body=body)
                    return await route.abort()  # too many redirects
                except Exception:
                    try:
                        await route.abort()
                    except Exception:
                        pass

            await ctx.route("**/*", handle)
            if hasattr(ctx, "route_web_socket"):

                async def no_ws(ws: Any) -> None:
                    await ws.close()

                await ctx.route_web_socket("**/*", no_ws)

            resp = await page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
            if resp is None or resp.status != 200:
                return None
            try:  # let data calls finish; a page that never goes idle keeps what it has
                await page.wait_for_load_state("networkidle", timeout=min(timeout_ms, 8000))
            except Exception:
                pass
            html = await page.content()
            raw = html.encode("utf-8")[: s.crawler_max_bytes]
            self.rendered += 1
            # Requests are fulfilled from Python, so the page URL stays the one asked for.
            return url, raw.decode("utf-8", errors="ignore")
        finally:
            try:
                await ctx.unroute_all(behavior="ignoreErrors")
            finally:
                await ctx.close()

    async def _stop(self) -> None:
        try:
            if self._browser is not None:
                await self._browser.close()
        finally:
            self._browser = None
            if self._pw is not None:
                await self._pw.stop()
                self._pw = None

    async def aclose(self) -> None:
        async with self._lock:
            await self._stop()
