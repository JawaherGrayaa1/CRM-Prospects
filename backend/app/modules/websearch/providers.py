"""Web search engines behind one interface (same idea as scoring/llm.py).

- `searxng`: a self-hosted SearXNG instance. Free, no key. It relays queries to public
  engines, which may rate-limit it, so queries are sent slowly and one at a time.
- `brave`: the Brave Search API. Needs a key, more dependable.
- `none`: live search is off.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import httpx

from app.core.config import Settings


@dataclass(frozen=True)
class SearchHit:
    url: str
    title: str = ""
    snippet: str = ""


class WebSearchError(Exception):
    """This query failed; `fatal` means the next ones would fail the same way."""

    def __init__(self, message: str, *, fatal: bool = False):
        super().__init__(message)
        self.fatal = fatal


class WebSearchProvider(Protocol):
    name: str
    delay_s: float  # pause between two queries

    async def search(self, query: str) -> list[SearchHit]: ...

    async def aclose(self) -> None: ...


class _HttpProvider:
    name = ""

    def __init__(self, s: Settings, client: httpx.AsyncClient | None = None):
        self._own_client = client is None
        self._client = client or httpx.AsyncClient(timeout=s.web_search_timeout_s)

    async def aclose(self) -> None:
        if self._own_client:
            await self._client.aclose()

    async def _get(self, url: str, params: dict, headers: dict | None = None) -> dict:
        try:
            r = await self._client.get(url, params=params, headers=headers)
        except httpx.ConnectError as e:
            raise WebSearchError(f"{self.name}: cannot connect", fatal=True) from e
        except httpx.HTTPError as e:
            raise WebSearchError(f"{self.name}: {type(e).__name__}") from e
        if r.status_code != 200:
            # 401/402/403: bad key, no credit left, or JSON output disabled in SearXNG.
            fatal = r.status_code in (401, 402, 403)
            raise WebSearchError(f"{self.name}: HTTP {r.status_code}", fatal=fatal)
        try:
            data = r.json()
        except ValueError as e:
            raise WebSearchError(f"{self.name}: response is not JSON") from e
        if not isinstance(data, dict):
            raise WebSearchError(f"{self.name}: unexpected response")
        return data


def _hits(rows: object, snippet_key: str) -> list[SearchHit]:
    out = []
    for r in rows if isinstance(rows, list) else []:
        if isinstance(r, dict) and isinstance(r.get("url"), str):
            out.append(
                SearchHit(r["url"], str(r.get("title") or ""), str(r.get(snippet_key) or ""))
            )
    return out


class SearxngProvider(_HttpProvider):
    name = "searxng"

    def __init__(self, s: Settings, client: httpx.AsyncClient | None = None):
        super().__init__(s, client)
        self._url = s.web_search_searxng_url.rstrip("/") + "/search"
        self.delay_s = s.web_search_searxng_delay_s

    async def search(self, query: str) -> list[SearchHit]:
        data = await self._get(
            self._url,
            {"q": query, "format": "json", "language": "fr", "categories": "general"},
        )
        hits = _hits(data.get("results"), "content")
        blocked = data.get("unresponsive_engines") or []
        if not hits and blocked:
            # SearXNG answers 200 with no results when every engine refused it.
            detail = ", ".join(": ".join(map(str, e)) for e in blocked if isinstance(e, list))
            raise WebSearchError(f"searxng: engines unavailable ({detail})"[:300])
        return hits


class BraveProvider(_HttpProvider):
    name = "brave"
    _URL = "https://api.search.brave.com/res/v1/web/search"
    delay_s = 0.2

    def __init__(self, s: Settings, client: httpx.AsyncClient | None = None):
        super().__init__(s, client)
        self._key = s.brave_api_key.get_secret_value() if s.brave_api_key else ""

    async def search(self, query: str) -> list[SearchHit]:
        data = await self._get(
            self._URL,
            {"q": query, "count": 20, "search_lang": "fr"},
            {"X-Subscription-Token": self._key, "Accept": "application/json"},
        )
        return _hits((data.get("web") or {}).get("results"), "description")


def get_web_search(s: Settings) -> WebSearchProvider | None:
    """The configured engine, or None when live search is off or incomplete."""
    if s.web_search_provider == "searxng" and s.web_search_searxng_url:
        return SearxngProvider(s)
    if s.web_search_provider == "brave" and s.brave_api_key and s.brave_api_key.get_secret_value():
        return BraveProvider(s)
    return None
