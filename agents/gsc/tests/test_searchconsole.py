import json

import httpx
import pytest

from gsc_agent.searchconsole import IndexStatus, SearchConsole, SearchConsoleError
from gsc_fake import PERMISSION, FakeSearchConsole, with_data

SITE = "sc-domain:rytangle.com"


def make(fake: FakeSearchConsole) -> SearchConsole:
    client = httpx.Client(transport=httpx.MockTransport(fake.handler))
    return SearchConsole(client, lambda: "tok-1", SITE)


def test_performance_asks_for_the_dates_and_dimension_and_encodes_the_site():
    fake = with_data()
    make(fake).performance("2026-10-01", "2026-10-28", "query", 25)
    first = fake.requests[0]
    assert "sc-domain%3Arytangle.com" in first.url.raw_path.decode()
    assert first.headers["authorization"] == "Bearer tok-1"
    assert json.loads(first.content) == {
        "startDate": "2026-10-01", "endDate": "2026-10-28", "dimensions": ["query"], "rowLimit": 25}


def test_performance_returns_rows_and_totals():
    result = make(with_data()).performance("2026-10-01", "2026-10-28", "query", 25)
    assert [(r.key, r.clicks, r.impressions) for r in result.rows] == [
        ("tacit knowledge", 4, 120), ("rytangle", 3, 9)]
    assert result.rows[0].position == pytest.approx(8.2)
    assert (result.totals.clicks, result.totals.impressions) == (7, 129)


def test_performance_with_no_data_returns_no_rows_and_zero_totals():
    result = make(FakeSearchConsole()).performance("2026-10-01", "2026-10-28", "page", 25)
    assert result.rows == []
    assert (result.totals.clicks, result.totals.impressions) == (0, 0)


def test_limit_is_capped_at_100():
    fake = with_data()
    make(fake).performance("2026-10-01", "2026-10-28", "query", 500)
    assert json.loads(fake.requests[0].content)["rowLimit"] == 100


def test_a_permission_refusal_names_the_fix():
    fake = FakeSearchConsole()
    fake.refuse = PERMISSION
    with pytest.raises(SearchConsoleError) as error:
        make(fake).performance("2026-10-01", "2026-10-28", "query", 25)
    assert "service account" in str(error.value)
    assert "Users and permissions" in str(error.value)


def test_sitemaps_are_listed_with_last_download_and_error_counts():
    fake = FakeSearchConsole()
    fake.sitemaps = [{"path": "https://rytangle.com/sitemap.xml", "lastDownloaded": "2026-10-30T04:00:00Z",
                      "errors": "0", "warnings": "2", "isPending": False}]
    [sitemap] = make(fake).sitemaps()
    assert (sitemap.path, sitemap.last_downloaded, sitemap.errors, sitemap.warnings) == (
        "https://rytangle.com/sitemap.xml", "2026-10-30T04:00:00Z", 0, 2)


def test_inspect_reports_the_verdict_and_last_crawl():
    fake = FakeSearchConsole()
    fake.inspection = {"verdict": "PASS", "coverageState": "Submitted and indexed",
                       "lastCrawlTime": "2026-10-29T10:00:00Z"}
    status = make(fake).inspect("https://rytangle.com/pricing")
    assert status == IndexStatus("PASS", "Submitted and indexed", "2026-10-29T10:00:00Z")
    body = json.loads(fake.requests[0].content)
    assert body == {"inspectionUrl": "https://rytangle.com/pricing", "siteUrl": SITE}
