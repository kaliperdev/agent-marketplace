from datetime import date

import httpx

from gsc_agent.searchconsole import SearchConsole
from gsc_agent.tools import make_gsc_tools
from gsc_fake import PERMISSION, FakeSearchConsole, with_data

SITE = "sc-domain:rytangle.com"


def tools(fake: FakeSearchConsole) -> dict:
    console = SearchConsole(httpx.Client(transport=httpx.MockTransport(fake.handler)), lambda: "tok", SITE)
    made = make_gsc_tools(console, today=lambda: date(2026, 11, 3))
    return {t.name: t.func for t in made}  # .func: the tuple a content_and_artifact tool returns


def test_search_performance_leads_with_the_dates_and_totals():
    text, rows = tools(with_data())["search_performance"]("2026-10-01", "2026-10-28")
    lines = text.splitlines()
    assert lines[0].startswith("Search Console, 2026-10-01 to 2026-10-28")
    assert "7 clicks" in lines[1] and "129 impressions" in lines[1]
    assert any(line.startswith("tacit knowledge\t4\t120") for line in lines)
    assert any(line.startswith("rytangle\t3\t9") for line in lines)
    assert rows["columns"] == ["query", "clicks", "impressions", "ctr", "position"]


def test_search_performance_with_no_rows_says_nothing_found_with_the_dates():
    text, rows = tools(FakeSearchConsole())["search_performance"]("2026-10-01", "2026-10-28")
    assert text == ("no matches for: 'search data for 2026-10-01 to 2026-10-28' "
                    "in Search Console for sc-domain:rytangle.com")
    assert rows["rows"] == []


def test_a_full_page_of_rows_says_there_may_be_more():
    text, rows = tools(with_data())["search_performance"]("2026-10-01", "2026-10-28", "query", 2)
    assert "there may be more" in text
    assert rows["truncated"] is True


def test_a_backwards_range_is_refused_in_words():
    text, _ = tools(with_data())["search_performance"]("2026-10-28", "2026-10-01")
    assert "start_date is after end_date" in text


def test_a_future_end_date_is_refused_and_the_lag_is_explained():
    text, _ = tools(with_data())["search_performance"]("2026-10-01", "2026-11-10")
    assert "Search Console data arrives 2 to 3 days late" in text


def test_a_date_that_is_not_a_date_is_refused_in_words():
    text, _ = tools(with_data())["search_performance"]("last month", "2026-10-28")
    assert "YYYY-MM-DD" in text


def test_by_must_be_query_page_or_date():
    text, _ = tools(with_data())["search_performance"]("2026-10-01", "2026-10-28", "country")
    assert all(word in text for word in ("query", "page", "date"))


def test_list_sitemaps_lists_each_with_last_download_and_errors():
    fake = FakeSearchConsole()
    fake.sitemaps = [{"path": "https://rytangle.com/sitemap.xml", "lastDownloaded": "2026-10-30T04:00:00Z",
                      "errors": "0", "warnings": "2"}]
    text, _ = tools(fake)["list_sitemaps"]()
    assert "https://rytangle.com/sitemap.xml" in text
    assert "last downloaded 2026-10-30" in text and "0 errors" in text and "2 warnings" in text


def test_no_sitemaps_says_so():
    text, _ = tools(FakeSearchConsole())["list_sitemaps"]()
    assert text == "no sitemaps are submitted to Search Console for sc-domain:rytangle.com"


def test_check_page_indexed_reports_verdict_and_last_crawl():
    fake = FakeSearchConsole()
    fake.inspection = {"verdict": "PASS", "coverageState": "Submitted and indexed",
                       "lastCrawlTime": "2026-10-29T10:00:00Z"}
    text, _ = tools(fake)["check_page_indexed"]("https://rytangle.com/pricing")
    assert "PASS" in text and "Submitted and indexed" in text and "last crawled 2026-10-29" in text


def test_a_google_refusal_reaches_the_model_as_text():
    fake = FakeSearchConsole()
    fake.refuse = PERMISSION
    for name, args in (("search_performance", ("2026-10-01", "2026-10-28")), ("list_sitemaps", ()),
                       ("check_page_indexed", ("https://rytangle.com/",))):
        text, rows = tools(fake)[name](*args)
        assert "Users and permissions" in text, name
        assert rows["rows"] == []
