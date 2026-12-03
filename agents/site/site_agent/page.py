"""What an SEO check needs from one HTML page: title, description, headings,
how many words of visible text, and the links."""

from __future__ import annotations

from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import urldefrag, urljoin, urlsplit

SKIPPED = {"script", "style", "noscript", "template", "title"}  # their text is not on the page
HEADINGS = {f"h{n}": n for n in range(1, 7)}


@dataclass(frozen=True)
class PageFacts:
    title: str
    description: str
    headings: list[tuple[int, str]]
    word_count: int
    links: list[str]


class _Reader(HTMLParser):
    def __init__(self, base_url: str) -> None:
        super().__init__()  # convert_charrefs is on: entities arrive decoded
        self.base_url = base_url
        self.title = ""
        self.description = ""
        self.headings: list[tuple[int, str]] = []
        self.words = 0
        self.links: list[str] = []
        self._skipping: list[str] = []
        self._in_title = False
        self._heading: tuple[int, list[str]] | None = None

    def handle_starttag(self, tag: str, attrs: list) -> None:
        values = dict(attrs)
        if tag in SKIPPED:
            self._skipping.append(tag)
        if tag == "title":
            self._in_title = True
        elif tag == "meta" and (values.get("name") or "").lower() == "description":
            self.description = " ".join((values.get("content") or "").split())
        elif tag in HEADINGS:
            self._heading = (HEADINGS[tag], [])
        elif tag == "a":
            self._add_link(values.get("href") or "")

    def handle_endtag(self, tag: str) -> None:
        if tag in SKIPPED and tag in self._skipping:
            self._skipping.remove(tag)
        if tag == "title":
            self._in_title = False
        elif tag in HEADINGS and self._heading and self._heading[0] == HEADINGS[tag]:
            text = " ".join(" ".join(self._heading[1]).split())
            if text:
                self.headings.append((self._heading[0], text))
            self._heading = None

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title = " ".join(f"{self.title} {data}".split())
        if self._skipping:
            return
        self.words += len(data.split())
        if self._heading:
            self._heading[1].append(data)

    def _add_link(self, href: str) -> None:
        if not href.strip():
            return
        url, _ = urldefrag(urljoin(self.base_url, href.strip()))
        if urlsplit(url).scheme in ("http", "https") and url not in self.links:
            self.links.append(url)


def parse_page(html: str, base_url: str) -> PageFacts:
    reader = _Reader(base_url)
    reader.feed(html)
    reader.close()
    return PageFacts(reader.title, reader.description, reader.headings, reader.words, reader.links)
