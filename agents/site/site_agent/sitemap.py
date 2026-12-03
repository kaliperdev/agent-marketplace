"""The list of a site's pages: its sitemap, else the links on its home page."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from urllib.parse import urljoin

from site_agent.fetch import FetchFailed, OffSite, SafeFetcher
from site_agent.page import parse_page

CHILD_SITEMAPS = 5  # a sitemap index is followed one level, this many children at most


def _locs(body: bytes) -> tuple[bool, list[str]]:
    """(is a sitemap index, every <loc> text). A body that is not XML has none."""
    try:
        root = ET.fromstring(body)  # expat refuses entity bombs; the body is size-capped by the fetcher
    except ET.ParseError:
        return False, []
    local = lambda tag: tag.rsplit("}", 1)[-1]
    return local(root.tag) == "sitemapindex", [(e.text or "").strip() for e in root.iter() if local(e.tag) == "loc" and e.text]


def _read(fetcher: SafeFetcher, url: str) -> bytes | None:
    try:
        got = fetcher.get(url)
    except (OffSite, FetchFailed):
        return None
    return got.body if got.status == 200 else None


def _unique(urls: list[str], fetcher: SafeFetcher) -> list[str]:
    seen: list[str] = []
    for url in urls:
        if url and fetcher.allows(url) and url not in seen:
            seen.append(url)
    return seen


def page_urls(fetcher: SafeFetcher, site_url: str, limit: int = 50) -> tuple[list[str], bool, str]:
    """The pages, whether the list was cut at `limit`, and where it came from
    ("sitemap" or "home page links"). Addresses off the site are dropped."""
    body = _read(fetcher, urljoin(site_url, "/sitemap.xml"))
    urls: list[str] = []
    if body is not None:
        is_index, found = _locs(body)
        if is_index:
            for child in found[:CHILD_SITEMAPS]:
                child_body = _read(fetcher, child) if fetcher.allows(child) else None
                urls += _locs(child_body)[1] if child_body is not None else []
        else:
            urls = found
    urls = _unique(urls, fetcher)
    source = "sitemap"
    if not urls:
        home = fetcher.get(site_url)
        links = parse_page(home.body.decode("utf-8", "replace"), home.url).links if home.status == 200 else []
        urls, source = _unique([home.url, *links], fetcher), "home page links"
    return urls[:limit], len(urls) > limit, source
