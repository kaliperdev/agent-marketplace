from site_agent.sitemap import page_urls
from site_fake import FakeSite, sitemap_index, urlset

HOME = '<html><body><a href="/a">A</a><a href="/b">B</a><a href="https://other.example/x">X</a></body></html>'


def test_a_plain_sitemap_lists_its_pages():
    site = FakeSite({"/sitemap.xml": (200, "application/xml", urlset(
        "https://rytangle.com", "https://rytangle.com/pricing", "https://rytangle.com/demo"))})
    assert page_urls(site.fetcher(), "https://rytangle.com/") == (
        ["https://rytangle.com", "https://rytangle.com/pricing", "https://rytangle.com/demo"], False, "sitemap")


def test_a_sitemap_index_is_followed_one_level():
    site = FakeSite({
        "/sitemap.xml": (200, "application/xml", sitemap_index("https://rytangle.com/s1.xml", "https://rytangle.com/s2.xml")),
        "/s1.xml": (200, "application/xml", urlset("https://rytangle.com/one")),
        "/s2.xml": (200, "application/xml", urlset("https://rytangle.com/two")),
    })
    urls, cut, source = page_urls(site.fetcher(), "https://rytangle.com/")
    assert (urls, cut, source) == (["https://rytangle.com/one", "https://rytangle.com/two"], False, "sitemap")


def test_a_list_over_the_limit_is_cut_and_marked():
    site = FakeSite({"/sitemap.xml": (200, "application/xml", urlset(*[f"https://rytangle.com/p{i}" for i in range(3)]))})
    urls, cut, _ = page_urls(site.fetcher(), "https://rytangle.com/", limit=2)
    assert (urls, cut) == (["https://rytangle.com/p0", "https://rytangle.com/p1"], True)


def test_pages_outside_the_site_in_a_sitemap_are_dropped():
    site = FakeSite({"/sitemap.xml": (200, "application/xml", urlset("https://rytangle.com/in", "https://other.example/out"))})
    assert page_urls(site.fetcher(), "https://rytangle.com/")[0] == ["https://rytangle.com/in"]
    assert "other.example" not in site.hosts


def test_no_sitemap_falls_back_to_internal_links_from_the_home_page():
    site = FakeSite({"/": (200, "text/html", HOME)})
    urls, cut, source = page_urls(site.fetcher(), "https://rytangle.com/")
    assert (urls, cut, source) == (["https://rytangle.com/", "https://rytangle.com/a", "https://rytangle.com/b"],
                                   False, "home page links")
    assert "other.example" not in site.hosts
