"""Google Search Console, as far as this agent asks it, for httpx.MockTransport.

Shaped like Google's answers: a search-analytics query with no dimensions
returns one row of totals, and a query with no data returns no "rows" key at
all (not an empty list). Written from Google's documentation, not recorded from
a live property.
"""

from __future__ import annotations

import json

import httpx

PERMISSION = "User does not have sufficient permission for site 'sc-domain:rytangle.com'."


class FakeSearchConsole:
    def __init__(self) -> None:
        self.rows_by_dimension: dict[str, list[dict]] = {}
        self.totals: dict | None = None
        self.sitemaps: list[dict] = []
        self.inspection: dict = {}
        self.refuse: str | None = None
        self.requests: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.refuse:
            return httpx.Response(403, json={"error": {"code": 403, "message": self.refuse}})
        path = request.url.raw_path.decode().split("?")[0]
        if path.endswith("/searchAnalytics/query"):
            dimensions = json.loads(request.content).get("dimensions") or []
            if not dimensions:
                return httpx.Response(200, json={"rows": [self.totals]} if self.totals else {})
            rows = self.rows_by_dimension.get(dimensions[0], [])
            return httpx.Response(200, json={"rows": rows} if rows else {})
        if path.endswith("/sitemaps"):
            return httpx.Response(200, json={"sitemap": self.sitemaps} if self.sitemaps else {})
        if path.endswith("/urlInspection/index:inspect"):
            return httpx.Response(200, json={"inspectionResult": {"indexStatusResult": self.inspection}})
        return httpx.Response(404, json={"error": {"message": f"no such route {path}"}})


def with_data() -> FakeSearchConsole:
    fake = FakeSearchConsole()
    fake.rows_by_dimension["query"] = [
        {"keys": ["tacit knowledge"], "clicks": 4, "impressions": 120, "ctr": 0.0333, "position": 8.2},
        {"keys": ["rytangle"], "clicks": 3, "impressions": 9, "ctr": 0.3333, "position": 1.4},
    ]
    fake.totals = {"clicks": 7, "impressions": 129, "ctr": 0.0543, "position": 6.9}
    return fake
