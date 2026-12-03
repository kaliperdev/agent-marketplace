from site_agent.tools import make_site_tools
from site_fake import FakeSite, urlset

PRICING = """<html><head><title>Pricing | Rytangle</title><meta name="description" content="Plans and prices"></head>
<body><h1>Pricing</h1><h2>Starter</h2><p>Simple plans for teams.</p>
<a href="/demo">Demo</a><a href="/missing">Gone</a><a href="https://other.example/x">Elsewhere</a></body></html>"""
HOME = '<html><body><h1>Home</h1><a href="/a">A</a></body></html>'


def tools(site: FakeSite) -> dict:
    made = make_site_tools(site.fetcher(), "https://rytangle.com/")
    return {t.name: t.func for t in made}  # .func: the tuple a content_and_artifact tool returns


def test_list_site_pages_names_where_the_list_came_from():
    with_map = FakeSite({"/sitemap.xml": (200, "application/xml", urlset("https://rytangle.com/pricing"))})
    text, rows = tools(with_map)["list_site_pages"]()
    assert "its sitemap" in text and "https://rytangle.com/pricing" in text
    assert rows["columns"] == ["page"]
    without = FakeSite({"/": (200, "text/html", HOME)})
    text, _ = tools(without)["list_site_pages"]()
    assert "no sitemap was found" in text and "https://rytangle.com/a" in text


def test_read_site_page_reports_title_description_headings_words_and_link_counts():
    text, _ = tools(FakeSite({"/pricing": (200, "text/html", PRICING)}))["read_site_page"]("https://rytangle.com/pricing")
    lines = text.splitlines()
    assert lines[0] == "Page: https://rytangle.com/pricing"
    assert "title: Pricing | Rytangle (18 characters)" in lines
    assert "description: Plans and prices (16 characters)" in lines
    assert "h1: Pricing" in lines and "h2: Starter" in lines and "h1 count: 1" in lines
    assert "words: 9" in lines
    assert "links: 2 on this site, 1 elsewhere" in lines


def test_read_site_page_with_a_missing_title_says_missing_not_blank():
    page = "<html><body><h1>Hi</h1><p>some text here</p></body></html>"
    text, _ = tools(FakeSite({"/p": (200, "text/html", page)}))["read_site_page"]("https://rytangle.com/p")
    assert "title: MISSING" in text.splitlines() and "description: MISSING" in text.splitlines()


def test_a_pdf_is_reported_as_not_a_web_page():
    text, _ = tools(FakeSite({"/d.pdf": (200, "application/pdf", "%PDF")}))["read_site_page"]("https://rytangle.com/d.pdf")
    assert "is not a web page" in text and "application/pdf" in text


def test_a_page_with_no_readable_text_says_so_and_does_not_report_findings_from_it():
    page = '<html><body><div id="root"></div><script src="app.js"></script></body></html>'
    text, _ = tools(FakeSite({"/p": (200, "text/html", page)}))["read_site_page"]("https://rytangle.com/p")
    assert "no readable text" in text and "do not report this as an SEO finding" in text
    assert "MISSING" not in text


def test_a_missing_page_reports_the_status():
    text, _ = tools(FakeSite())["read_site_page"]("https://rytangle.com/gone")
    assert text == "https://rytangle.com/gone: the site answered 404"


def test_an_off_site_address_comes_back_as_text_and_is_never_requested():
    site = FakeSite()
    for name in ("read_site_page", "check_page_links"):
        text, _ = tools(site)[name]("https://evil.example/")
        assert "not on a site this agent may read" in text, name
    text, _ = tools(site)["list_site_pages"]("https://evil.example/")
    assert "not on a site this agent may read" in text
    assert site.requests == []


def many_links(n: int) -> str:
    return "<html><body>" + "".join(f'<a href="/p{i}">p{i}</a>' for i in range(n)) + "</body></html>"


def test_check_page_links_checks_only_internal_links_up_to_25_and_reports_each_status():
    pages = {"/": (200, "text/html", many_links(30)), **{f"/p{i}": (200, "text/html", "x") for i in range(30) if i != 3}}
    site = FakeSite(pages)
    text, rows = tools(site)["check_page_links"]("https://rytangle.com/")
    assert "checked 25 of 30 links on this site; 1 broken" in text
    assert "404\thttps://rytangle.com/p3" in text and "200\thttps://rytangle.com/p4" in text
    assert ("HEAD", "rytangle.com", "/p26") not in site.requests
    assert rows["truncated"] is True and len(rows["rows"]) == 25


def test_a_site_that_refuses_head_is_retried_with_get():
    site = FakeSite({"/": (200, "text/html", '<a href="/p0">x</a>'), "/p0": (200, "text/html", "x")})
    site.no_head = {"/p0"}
    text, _ = tools(site)["check_page_links"]("https://rytangle.com/")
    assert "200\thttps://rytangle.com/p0" in text
    assert ("GET", "rytangle.com", "/p0") in site.requests


def test_check_page_links_lists_external_links_without_fetching_them():
    site = FakeSite({"/pricing": (200, "text/html", PRICING), "/demo": (200, "text/html", "x")})
    text, _ = tools(site)["check_page_links"]("https://rytangle.com/pricing")
    assert "https://other.example/x" in text and "not checked" in text
    assert "other.example" not in site.hosts
    assert "404\thttps://rytangle.com/missing" in text
