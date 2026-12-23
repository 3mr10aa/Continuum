"""web_search is a registered tool with one backend, and that backend has to be there.

Nothing in the tree mentioned this tool at all, which is how it shipped registered and unable
to work: the import is lazy inside the call, so the module loads, the registry lists the tool,
the build is green, and a person's first search is the first thing that ever runs the import.
"""
from __future__ import annotations

import asyncio
import inspect
import unittest


class WebSearchBackendTests(unittest.TestCase):
    def test_the_only_backend_imports(self):
        """The name the backend imports lazily has to exist, or the first search is the failure.

        The import sits inside search(), so a ddgs release that renames DDGS leaves the module
        loading, the registry green and the person's first search broken. This asks the same
        question the call asks: does `from ddgs import DDGS` resolve, and is it callable.
        """
        import pytest

        pytest.importorskip("ddgs", reason="the 'web' extra (ddgs) is not installed in this "
                                          "environment: pip install -e .[web]")
        from ddgs import DDGS

        from continuum_mcp.web.duckduckgo import DuckDuckGoSearch

        self.assertIn("from ddgs import DDGS", inspect.getsource(DuckDuckGoSearch.search),
                      "the backend no longer imports DDGS from ddgs - say what it imports")
        self.assertTrue(callable(DDGS),
                        "ddgs exports no callable DDGS, so the lazy import inside search() "
                        "would fail on a person's first search")

    def test_the_registered_tool_goes_through_that_backend(self):
        from continuum_mcp import server

        tools = {tool.name: tool for tool in server.tool_registry()._tool_manager.list_tools()}
        self.assertIn("web_search", tools, "web_search is not registered at all")
        tool = tools["web_search"]
        function = getattr(tool, "fn", None) or getattr(tool, "func", None)
        self.assertIsNotNone(function, "the registered web_search has no callable")
        self.assertIn(
            "DuckDuckGoSearch", inspect.getsource(function),
            "web_search does not go through DuckDuckGoSearch any more - say what it uses",
        )

    def test_a_search_returns_hits_through_the_backend(self):
        """The path a person's first search takes, with the network replaced and nothing else."""
        import pytest

        pytest.importorskip("ddgs", reason="the 'web' extra (ddgs) is not installed in this "
                                          "environment: pip install -e .[web]")
        import ddgs

        from continuum_mcp.web.duckduckgo import DuckDuckGoSearch

        class FakeDDGS:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def text(self, query, max_results=5):
                return [{"title": "a hit", "href": "https://example.com/x", "body": "a snippet"}]

        real = ddgs.DDGS
        ddgs.DDGS = FakeDDGS
        try:
            hits = asyncio.run(DuckDuckGoSearch().search("anything"))
        finally:
            ddgs.DDGS = real
        self.assertEqual(len(hits), 1)
        self.assertEqual(str(hits[0].url), "https://example.com/x")
        self.assertEqual(hits[0].title, "a hit")
        self.assertEqual(hits[0].provider, "duckduckgo")
