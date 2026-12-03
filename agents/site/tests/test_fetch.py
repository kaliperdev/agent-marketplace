import httpx
import pytest

from site_agent.fetch import FetchFailed, OffSite, SafeFetcher, parse_sites


def fetcher(handler, hosts=("rytangle.com",), **kw) -> SafeFetcher:
    return SafeFetcher(httpx.Client(transport=httpx.MockTransport(handler)), hosts, **kw)


def ok(body=b"<html></html>", content_type="text/html; charset=utf-8"):
    return lambda request: httpx.Response(200, content=body, headers={"content-type": content_type})


def test_a_listed_host_and_its_www_twin_are_allowed():
    f = fetcher(ok())
    assert f.allows("https://rytangle.com/pricing")
    assert f.allows("https://www.rytangle.com/")
    assert f.allows("http://RYTANGLE.com")


def test_another_host_is_refused():
    f = fetcher(ok())
    assert not f.allows("https://evil.example/")
    assert not f.allows("https://rytangle.com.evil.example/")
    assert not f.allows("https://notrytangle.com/")


def test_only_http_and_https_are_allowed():
    f = fetcher(ok())
    assert not f.allows("file:///etc/passwd")
    assert not f.allows("ftp://rytangle.com/")


def test_an_address_off_the_site_is_refused_before_any_request():
    seen = []
    f = fetcher(lambda r: seen.append(r) or httpx.Response(200))
    with pytest.raises(OffSite) as error:
        f.get("https://evil.example/")
    assert "https://evil.example/ is not on a site this agent may read (rytangle.com)" in str(error.value)
    assert seen == []


def test_a_redirect_to_another_host_is_refused_and_never_requested():
    seen = []

    def handler(request):
        seen.append(request.url.host)
        return httpx.Response(301, headers={"location": "https://evil.example/landing"})

    with pytest.raises(OffSite):
        fetcher(handler).get("https://rytangle.com/old")
    assert seen == ["rytangle.com"]


def test_a_redirect_inside_the_site_is_followed():
    def handler(request):
        if request.url.path == "/old":
            return httpx.Response(301, headers={"location": "/new"})
        return httpx.Response(200, content=b"<html>new</html>", headers={"content-type": "text/html"})

    got = fetcher(handler).get("https://rytangle.com/old")
    assert (got.url, got.status, got.content_type, got.body) == (
        "https://rytangle.com/new", 200, "text/html", b"<html>new</html>")


def test_more_than_three_redirects_fail():
    def handler(request):
        n = int(request.url.path.strip("/") or 0)
        return httpx.Response(302, headers={"location": f"/{n + 1}"})

    with pytest.raises(FetchFailed) as error:
        fetcher(handler).get("https://rytangle.com/0")
    assert "redirect" in str(error.value)


def test_a_body_over_the_cap_is_cut_and_marked_truncated():
    got = fetcher(ok(b"x" * 500), max_bytes=100).get("https://rytangle.com/")
    assert len(got.body) == 100 and got.truncated is True
    assert fetcher(ok(b"x" * 50), max_bytes=100).get("https://rytangle.com/").truncated is False


def test_a_timeout_becomes_fetch_failed():
    def handler(request):
        raise httpx.ReadTimeout("too slow", request=request)

    with pytest.raises(FetchFailed) as error:
        fetcher(handler).get("https://rytangle.com/")
    assert "https://rytangle.com/" in str(error.value)


def test_parse_sites_accepts_commas_spaces_newlines_and_full_addresses():
    assert parse_sites("rytangle.com, https://www.Example.org/about\nblog.example.org  rytangle.com") == (
        "rytangle.com", "example.org", "blog.example.org")


def test_parse_sites_with_nothing_raises():
    for text in ("", "  ,\n "):
        with pytest.raises(ValueError, match="no site addresses given"):
            parse_sites(text)


def test_head_can_be_asked_for_and_returns_no_body():
    seen = []

    def handler(request):
        seen.append(request.method)
        return httpx.Response(200, headers={"content-type": "text/html"})

    got = fetcher(handler).get("https://rytangle.com/", method="HEAD")
    assert seen == ["HEAD"] and got.status == 200 and got.body == b""
