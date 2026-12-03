"""The agent's three tools: search performance, sitemaps, and index status."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date

from langchain_core.tools import BaseTool, tool

from agent_kit.rows import no_rows, nothing_found, table
from gsc_agent.searchconsole import MAX_ROWS, SearchConsole, SearchConsoleError

DIMENSIONS = ("query", "page", "date")
COLUMNS = ["clicks", "impressions", "ctr", "position"]
LAG = "Search Console data arrives 2 to 3 days late"


def _percent(ratio: float) -> str:
    return f"{ratio * 100:.1f}%"


def _check_dates(start_date: str, end_date: str, today: date) -> str | None:
    """Why the range cannot be asked for, in words the model can act on, or None."""
    try:
        start, end = date.fromisoformat(start_date), date.fromisoformat(end_date)
    except ValueError:
        return f"dates must look like YYYY-MM-DD (for example {today.isoformat()}); got {start_date!r} and {end_date!r}"
    if start > end:
        return f"start_date is after end_date ({start_date} > {end_date}): swap them"
    if end > today:
        return (f"end_date {end_date} is in the future. {LAG}, so end the range at least 3 days before "
                f"today ({today.isoformat()}).")
    return None


def make_gsc_tools(console: SearchConsole, today: Callable[[], date] = date.today) -> list[BaseTool]:
    @tool(response_format="content_and_artifact")
    def search_performance(start_date: str, end_date: str, by: str = "query", limit: int = 25) -> tuple:
        """How the company website performed in Google search over a date range: total
        clicks and impressions, then the top rows grouped by `by`: "query" (what people
        searched for), "page" (which page they landed on) or "date" (day by day). Dates
        are YYYY-MM-DD. Search Console data arrives 2 to 3 days late, so end the range
        at least 3 days before today; 28 days is a good default window. Returns at most
        `limit` rows (up to 100)."""
        if by not in DIMENSIONS:
            return f"by must be one of: {', '.join(DIMENSIONS)}; got {by!r}", no_rows()
        if problem := _check_dates(start_date, end_date, today()):
            return problem, no_rows()
        try:
            result = console.performance(start_date, end_date, by, limit)
        except SearchConsoleError as error:
            return str(error), no_rows()
        if not result.rows:
            return nothing_found(f"search data for {start_date} to {end_date}", f"Search Console for {console.site}")
        t = result.totals
        lines = [
            f"Search Console, {start_date} to {end_date} (by {by})",
            f"Totals: {t.clicks} clicks, {t.impressions} impressions, click-through rate {_percent(t.ctr)}, "
            f"average position {t.position:.1f}",
            f"{by}\tclicks\timpressions\tctr\tposition",
            *[f"{r.key}\t{r.clicks}\t{r.impressions}\t{_percent(r.ctr)}\t{r.position:.1f}" for r in result.rows],
        ]
        capped = len(result.rows) >= min(limit, MAX_ROWS)
        if capped:
            lines.append(f"(showing the top {len(result.rows)}; there may be more)")
        rows = [[r.key, r.clicks, r.impressions, _percent(r.ctr), round(r.position, 1)] for r in result.rows]
        return "\n".join(lines), table([by, *COLUMNS], rows, truncated=capped)

    @tool(response_format="content_and_artifact")
    def list_sitemaps() -> tuple:
        """List the sitemaps submitted to Search Console for this site, with when Google
        last read each one and how many errors and warnings it found."""
        try:
            sitemaps = console.sitemaps()
        except SearchConsoleError as error:
            return str(error), no_rows()
        if not sitemaps:
            return f"no sitemaps are submitted to Search Console for {console.site}", no_rows()
        lines = [f"{s.path}\tlast downloaded {s.last_downloaded[:10] or 'never'}\t{s.errors} errors\t"
                 f"{s.warnings} warnings" for s in sitemaps]
        rows = [[s.path, s.last_downloaded[:10], s.errors, s.warnings] for s in sitemaps]
        return "\n".join(lines), table(["sitemap", "last downloaded", "errors", "warnings"], rows, truncated=False)

    @tool(response_format="content_and_artifact")
    def check_page_indexed(page_url: str) -> tuple:
        """Ask Google whether one page of this site is in its index, by the page's full
        address (https://...). Says whether it passed, Google's coverage state (for
        example "Submitted and indexed") and when Google last crawled it. A page Google
        has not indexed will not appear in search."""
        try:
            status = console.inspect(page_url)
        except SearchConsoleError as error:
            return str(error), no_rows()
        crawled = f"last crawled {status.last_crawled[:10]}" if status.last_crawled else "never crawled"
        return f"{page_url}: {status.verdict or 'no verdict'}; {status.coverage or 'no coverage state'}; {crawled}", no_rows()

    return [search_performance, list_sitemaps, check_page_indexed]
