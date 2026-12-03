"""The agent's three tools: list a site's pages, read one, and check its links.

Every tool turns a refused or failed fetch into text for the model; nothing here
requests an address off the listed sites (the fetcher refuses, and the link check
never even asks about a link to another site)."""

from __future__ import annotations

from langchain_core.tools import BaseTool, tool

from agent_kit.rows import no_rows, table
from site_agent.fetch import FetchFailed, Fetched, OffSite, SafeFetcher
from site_agent.page import parse_page
from site_agent.sitemap import page_urls

LIST_LIMIT = 50
LINK_CHECKS = 25
HEADINGS_SHOWN = 20
EXTERNAL_SHOWN = 20
HTML_TYPES = {"text/html", "application/xhtml+xml"}


def _html(fetcher: SafeFetcher, url: str) -> tuple[Fetched | None, str]:
    """The page if it is a readable HTML page; else why not, as text."""
    try:
        got = fetcher.get(url)
    except (OffSite, FetchFailed) as error:
        return None, str(error)
    if got.status >= 400:
        return None, f"{url}: the site answered {got.status}"
    if got.content_type not in HTML_TYPES:
        return None, (f"{got.url} is not a web page (it is {got.content_type or 'an unknown type'}); "
                      "only HTML pages can be read")
    return got, ""


def _status(fetcher: SafeFetcher, url: str) -> int | str:
    """HEAD, retried once with GET for a site that refuses HEAD."""
    try:
        got = fetcher.get(url, method="HEAD")
        if got.status in (405, 501):
            got = fetcher.get(url)
        return got.status
    except OffSite:
        return "redirects off this site"
    except FetchFailed:
        return "failed"


def make_site_tools(fetcher: SafeFetcher, default_site: str) -> list[BaseTool]:
    @tool(response_format="content_and_artifact")
    def list_site_pages(site: str = "") -> tuple:
        """List the pages of the website, from its sitemap (or, if it has none, from the
        links on its home page). Call with no site to use the configured website.
        Returns page addresses to pass to read_site_page."""
        target = site.strip() or default_site
        if "://" not in target:
            target = f"https://{target}/"
        try:
            urls, cut, source = page_urls(fetcher, target, LIST_LIMIT)
        except (OffSite, FetchFailed) as error:
            return str(error), no_rows()
        where = "its sitemap" if source == "sitemap" else "the links on its home page (no sitemap was found)"
        head = f"{len(urls)} pages of {target}, from {where}"
        if cut:
            head += f"; the list is cut at {LIST_LIMIT}, there are more"
        return "\n".join([head, *urls]), table(["page"], [[u] for u in urls], truncated=cut)

    @tool(response_format="content_and_artifact")
    def read_site_page(page_url: str) -> tuple:
        """Read one page of the website by its full address: its title, meta description,
        headings, how many words of text it has, and how many links go to this site and
        elsewhere. A missing title or description is reported as MISSING. Only pages on
        the configured website can be read."""
        got, problem = _html(fetcher, page_url)
        if got is None:
            return problem, no_rows()
        facts = parse_page(got.body.decode("utf-8", "replace"), got.url)
        if not (facts.word_count or facts.title or facts.headings):
            return (f"{got.url}: no readable text was found. The page may be drawn by a browser script, so its "
                    "title and headings cannot be checked here; do not report this as an SEO finding.", no_rows())
        internal = [link for link in facts.links if fetcher.allows(link)]
        lines = [
            f"Page: {got.url}",
            f"title: {facts.title} ({len(facts.title)} characters)" if facts.title else "title: MISSING",
            f"description: {facts.description} ({len(facts.description)} characters)" if facts.description
            else "description: MISSING",
            *[f"h{level}: {text}" for level, text in facts.headings[:HEADINGS_SHOWN]],
        ]
        if len(facts.headings) > HEADINGS_SHOWN:
            lines.append(f"(first {HEADINGS_SHOWN} of {len(facts.headings)} headings)")
        lines += [
            f"h1 count: {sum(1 for level, _ in facts.headings if level == 1)}",
            f"words: {facts.word_count}",
            f"links: {len(internal)} on this site, {len(facts.links) - len(internal)} elsewhere",
        ]
        if got.truncated:
            lines.append("(the page was cut at the size limit; later content was not read)")
        return "\n".join(lines), no_rows()

    @tool(response_format="content_and_artifact")
    def check_page_links(page_url: str) -> tuple:
        """Check the links on one page of the website: each link to this site is requested
        (up to 25) and its status reported, broken ones first. Links to other websites
        are listed but never requested."""
        got, problem = _html(fetcher, page_url)
        if got is None:
            return problem, no_rows()
        links = parse_page(got.body.decode("utf-8", "replace"), got.url).links
        internal = [link for link in links if fetcher.allows(link)]
        elsewhere = [link for link in links if not fetcher.allows(link)]
        checked = [(link, _status(fetcher, link)) for link in internal[:LINK_CHECKS]]
        broken = [(link, s) for link, s in checked if not (isinstance(s, int) and s < 400)]
        working = [(link, s) for link, s in checked if (link, s) not in broken]
        capped = len(internal) > LINK_CHECKS
        lines = [f"Links on {got.url}: checked {len(checked)} of {len(internal)} links on this site; "
                 f"{len(broken)} broken.", *[f"{s}\t{link}" for link, s in [*broken, *working]]]
        if elsewhere:
            lines.append(f"{len(elsewhere)} links elsewhere, not checked (this agent reads only this site):")
            lines += elsewhere[:EXTERNAL_SHOWN]
            if len(elsewhere) > EXTERNAL_SHOWN:
                lines.append(f"(first {EXTERNAL_SHOWN} of {len(elsewhere)})")
        return "\n".join(lines), table(["link", "status"], [[link, s] for link, s in [*broken, *working]],
                                       truncated=capped)

    return [list_site_pages, read_site_page, check_page_links]
