import json
from pathlib import Path

from site_agent.server import build_tools

CATALOG = json.loads((Path(__file__).resolve().parents[1] / "catalog-1.0.0.json").read_text(encoding="utf-8"))


def test_the_server_offers_exactly_the_tools_its_catalog_entry_names():
    tools, problem = build_tools({"SITE_URLS": "rytangle.com"})
    assert problem is None
    assert sorted(t.name for t in tools) == sorted(CATALOG["router"]["agent"]["tools"])


def test_the_catalog_describes_each_tool_as_the_tool_describes_itself():
    tools, _ = build_tools({"SITE_URLS": "rytangle.com"})
    described = CATALOG["router"]["tool_descriptions"]
    assert {t.name: " ".join(t.description.split()) for t in tools} == {
        name: " ".join(text.split()) for name, text in described.items()}


def test_the_entry_names_no_write_tool():
    assert "writes" not in CATALOG["router"]["agent"]


def test_without_site_urls_it_offers_nothing_and_says_why():
    assert build_tools({}) == ([], "SITE_URLS is not set")
    assert build_tools({"SITE_URLS": " , "}) == ([], "SITE_URLS holds no site address")
