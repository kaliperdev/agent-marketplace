from site_agent.page import parse_page

PRICING = """<html><head><title>  Pricing |
 Rytangle </title><meta name="Description" content="Plans &amp; prices"><style>.x{}</style></head>
<body><h1>Pricing</h1><p>Simple plans for teams.</p><h2>Starter</h2>
<script>var a = "ignore these words";</script>
<a href="/demo">Demo</a><a href="/demo#top">Demo again</a><a href="https://other.example/x">Elsewhere</a>
<a href="mailto:a@b.example">Mail</a><a href="javascript:void(0)">Nothing</a></body></html>"""


def test_parse_page_reads_title_description_and_headings():
    page = parse_page(PRICING, "https://rytangle.com/pricing")
    assert page.title == "Pricing | Rytangle"
    assert page.description == "Plans & prices"
    assert page.headings == [(1, "Pricing"), (2, "Starter")]


def test_word_count_ignores_script_style_and_the_title():
    html = "<html><head><title>one two three</title></head><body><p>one two</p><script>three four five</script><style>six</style></body></html>"
    assert parse_page(html, "https://rytangle.com/").word_count == 2


def test_links_are_absolute_unique_and_only_web_addresses():
    page = parse_page(PRICING, "https://rytangle.com/pricing")
    assert page.links == ["https://rytangle.com/demo", "https://other.example/x"]


def test_a_page_with_no_text_has_word_count_zero_and_no_title():
    page = parse_page('<html><head></head><body><div id="root"></div><script src="app.js"></script></body></html>',
                      "https://rytangle.com/")
    assert (page.title, page.description, page.headings, page.word_count, page.links) == ("", "", [], 0, [])
