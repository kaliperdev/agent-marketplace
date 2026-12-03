"""Fetching pages from the sites an admin listed, and nowhere else.

The one rule: an address is requested only if its host is on the list, checked
BEFORE every request, including each hop of a redirect (the client must not
follow redirects itself: build it with follow_redirects=False). A redirect to
another host is refused and never requested.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

import httpx

REDIRECTS = (301, 302, 303, 307, 308)


class OffSite(RuntimeError):
    """The address is not on a site this agent may read."""


class FetchFailed(RuntimeError):
    """The page could not be fetched: a timeout, a network error, too many redirects."""


@dataclass(frozen=True)
class Fetched:
    url: str  # the address finally read, after any redirects inside the site
    status: int
    content_type: str  # the media type only, lower-case
    body: bytes
    truncated: bool


def _site(host: str | None) -> str:
    host = (host or "").lower()
    return host[4:] if host.startswith("www.") else host


def parse_sites(text: str) -> tuple[str, ...]:
    """The hosts from the form value: separated by commas, spaces or newlines, each a
    bare host or a full address. `www.` is dropped, so a site and its www twin are one."""
    hosts: list[str] = []
    for token in re.split(r"[,\s]+", text.strip()):
        if not token:
            continue
        host = _site(urlsplit(token).hostname if "://" in token else token.split("/")[0])
        if host and host not in hosts:
            hosts.append(host)
    if not hosts:
        raise ValueError("no site addresses given")
    return tuple(hosts)


class SafeFetcher:
    def __init__(self, client: httpx.Client, allowed_hosts: tuple[str, ...], max_bytes: int = 2_000_000,
                 max_redirects: int = 3) -> None:
        self._client = client
        self.allowed_hosts = allowed_hosts
        self._max_bytes = max_bytes
        self._max_redirects = max_redirects

    def allows(self, url: str) -> bool:
        parts = urlsplit(url)
        return parts.scheme in ("http", "https") and _site(parts.hostname) in self.allowed_hosts

    def get(self, url: str, method: str = "GET") -> Fetched:
        current = url
        for hop in range(self._max_redirects + 1):
            if not self.allows(current):
                raise OffSite(f"{current} is not on a site this agent may read ({', '.join(self.allowed_hosts)})")
            try:
                with self._client.stream(method, current) as response:
                    if response.status_code in REDIRECTS and response.headers.get("location"):
                        if hop == self._max_redirects:
                            raise FetchFailed(f"{url}: more than {self._max_redirects} redirects")
                        current = urljoin(current, response.headers["location"])
                        continue
                    body, truncated = b"", False
                    for chunk in response.iter_bytes():
                        body += chunk
                        if len(body) > self._max_bytes:
                            body, truncated = body[: self._max_bytes], True
                            break
                    return Fetched(current, response.status_code,
                                   response.headers.get("content-type", "").split(";")[0].strip().lower(),
                                   body, truncated)
            except httpx.HTTPError as error:
                raise FetchFailed(f"could not fetch {current}: {error or type(error).__name__}") from error
        raise FetchFailed(f"{url}: more than {self._max_redirects} redirects")  # unreachable: the loop returns or raises
