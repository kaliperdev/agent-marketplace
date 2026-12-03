"""Read-only Google Search Console: search performance, sitemaps, and whether
Google has indexed a page. Nothing here writes.

Written from Google's documentation, not recorded from a live property:
  POST /webmasters/v3/sites/{site}/searchAnalytics/query
  GET  /webmasters/v3/sites/{site}/sitemaps
  POST /v1/urlInspection/index:inspect
with the scope webmasters.readonly. `site` is the property exactly as Search
Console names it (sc-domain:example.com, or https://example.com/), URL-encoded.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import quote

import httpx

API = "https://searchconsole.googleapis.com"
SCOPE = "https://www.googleapis.com/auth/webmasters.readonly"
MAX_ROWS = 100  # a ceiling: the list goes to the model whole

TokenProvider = Callable[[], str]


class SearchConsoleError(RuntimeError):
    """A request was refused or unusable. The message is what the model reads."""


@dataclass(frozen=True)
class PerformanceRow:
    key: str
    clicks: int
    impressions: int
    ctr: float
    position: float


@dataclass(frozen=True)
class Totals:
    clicks: int
    impressions: int
    ctr: float
    position: float


@dataclass(frozen=True)
class PerformanceResult:
    rows: list[PerformanceRow]
    totals: Totals


@dataclass(frozen=True)
class SitemapInfo:
    path: str
    last_downloaded: str
    errors: int
    warnings: int
    is_pending: bool


@dataclass(frozen=True)
class IndexStatus:
    verdict: str
    coverage: str
    last_crawled: str


def refusal_message(response: httpx.Response, site: str) -> str:
    try:
        said = str(response.json()["error"]["message"])
    except (ValueError, KeyError, TypeError):
        said = response.text[:200]
    if response.status_code == 403 and "permission" in said.lower():
        return (f"Google refused: this service account is not a user on {site}. In Search Console open "
                "Settings, Users and permissions, and add the service account's email address.")
    return f"Search Console refused ({response.status_code}): {said}"


class SearchConsole:
    def __init__(self, client: httpx.Client, token_provider: TokenProvider, site: str) -> None:
        self._client = client
        self._token = token_provider
        self.site = site

    def _call(self, method: str, path: str, body: dict | None = None) -> dict:
        response = self._client.request(method, f"{API}{path}", json=body,
                                        headers={"authorization": f"Bearer {self._token()}"})
        if response.status_code >= 400:
            raise SearchConsoleError(refusal_message(response, self.site))
        return response.json()

    def _site_path(self) -> str:
        return f"/webmasters/v3/sites/{quote(self.site, safe='')}"

    def performance(self, start: str, end: str, by: str, limit: int) -> PerformanceResult:
        dates = {"startDate": start, "endDate": end}
        rows = self._call("POST", f"{self._site_path()}/searchAnalytics/query",
                          {**dates, "dimensions": [by], "rowLimit": min(limit, MAX_ROWS)}).get("rows", [])
        total = (self._call("POST", f"{self._site_path()}/searchAnalytics/query", dates).get("rows") or [{}])[0]
        return PerformanceResult(
            rows=[PerformanceRow(r["keys"][0], round(r["clicks"]), round(r["impressions"]),
                                 float(r["ctr"]), float(r["position"])) for r in rows],
            totals=Totals(round(total.get("clicks", 0)), round(total.get("impressions", 0)),
                          float(total.get("ctr", 0)), float(total.get("position", 0))),
        )

    def sitemaps(self) -> list[SitemapInfo]:
        items = self._call("GET", f"{self._site_path()}/sitemaps").get("sitemap", [])
        return [SitemapInfo(i["path"], i.get("lastDownloaded", ""), int(i.get("errors", 0)),
                            int(i.get("warnings", 0)), bool(i.get("isPending", False))) for i in items]

    def inspect(self, page_url: str) -> IndexStatus:
        data = self._call("POST", "/v1/urlInspection/index:inspect",
                          {"inspectionUrl": page_url, "siteUrl": self.site})
        status = data.get("inspectionResult", {}).get("indexStatusResult", {})
        return IndexStatus(status.get("verdict", ""), status.get("coverageState", ""),
                           status.get("lastCrawlTime", ""))
