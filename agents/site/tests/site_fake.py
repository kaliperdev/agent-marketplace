"""A small website, for httpx.MockTransport: pages by path, served on any host.

pages maps a path to (status, content_type, body). A 3xx status serves its body
as the Location header. Every request is recorded as (method, host, path), so a
test can say which hosts were ever asked.
"""

from __future__ import annotations

import httpx

from site_agent.fetch import SafeFetcher


class FakeSite:
    def __init__(self, pages: dict[str, tuple[int, str, str]] | None = None) -> None:
        self.pages = pages or {}
        self.no_head: set[str] = set()  # paths that answer HEAD with 405
        self.requests: list[tuple[str, str, str]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append((request.method, request.url.host, request.url.path))
        status, content_type, body = self.pages.get(request.url.path, (404, "text/html", "not found"))
        if request.method == "HEAD" and request.url.path in self.no_head:
            return httpx.Response(405)
        headers = {"content-type": content_type}
        if 300 <= status < 400:
            return httpx.Response(status, headers={**headers, "location": body})
        return httpx.Response(status, headers=headers, content=b"" if request.method == "HEAD" else body.encode())

    def fetcher(self, hosts: tuple[str, ...] = ("rytangle.com",), **kw) -> SafeFetcher:
        return SafeFetcher(httpx.Client(transport=httpx.MockTransport(self.handler)), hosts, **kw)

    @property
    def hosts(self) -> set[str]:
        return {host for _, host, _ in self.requests}


def urlset(*locs: str) -> str:
    entries = "".join(f"<url><loc>{loc}</loc></url>" for loc in locs)
    return f'<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{entries}</urlset>'


def sitemap_index(*locs: str) -> str:
    entries = "".join(f"<sitemap><loc>{loc}</loc></sitemap>" for loc in locs)
    return f'<?xml version="1.0"?><sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{entries}</sitemapindex>'
