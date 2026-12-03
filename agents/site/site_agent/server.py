"""The website reader as its own MCP server (catalog kind "mcp", agent id site).

SITE_URLS lists the sites it may read; it reads nothing else, redirects included.

  python -m site_agent.server
"""

from __future__ import annotations

import os
from collections.abc import Mapping

import httpx

from agent_kit.mcp_server import serve
from agent_kit.settings import credential, missing
from site_agent.fetch import SafeFetcher, parse_sites
from site_agent.tools import make_site_tools

HTTP_TIMEOUT_SECONDS = 10.0
USER_AGENT = "RytangleSiteReader/1.0 (+https://rytangle.com)"


def build_tools(env: Mapping[str, str], client: httpx.Client | None = None) -> tuple[list, str | None]:
    """The tools, or none and why."""
    problem = missing(env, ["SITE_URLS"])
    if problem:
        return [], problem
    try:
        hosts = parse_sites(credential(env, "SITE_URLS") or "")
    except ValueError:
        return [], "SITE_URLS holds no site address"
    # The fetcher follows redirects itself, one checked hop at a time.
    client = client or httpx.Client(timeout=HTTP_TIMEOUT_SECONDS, follow_redirects=False,
                                    headers={"user-agent": USER_AGENT})
    return list(make_site_tools(SafeFetcher(client, hosts), f"https://{hosts[0]}/")), None


def main() -> None:
    tools, problem = build_tools(os.environ)
    serve(tools, int(os.environ.get("PORT") or 8080), problem, name="site")


if __name__ == "__main__":
    main()
