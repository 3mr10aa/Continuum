"""Reading the tool list must not build a second server.

`registry_with_platform()` called `server.create_mcp_server()` to answer "which tools exist".
That is a whole FastMCP: a second runtime dict, a second registration of the drawing, Autodesk
and Unified tools, a second Collector. In an API-only engine the chat catalogue is the first
thing to ask, so the cost landed on the first chat turn - and the tools it executed ran against
a different runtime than the MCP surface's.

The registry that is built once is `server.tool_registry()`. The catalogue reads it.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp import server as server_module


class SingleBuildTests(unittest.TestCase):
    def setUp(self):
        self._saved_registry = server_module._REGISTRY
        server_module._REGISTRY = None
        self.calls = 0
        self._real = server_module.create_mcp_server

        def counting(*args, **kwargs):
            self.calls += 1
            return self._real(*args, **kwargs)

        server_module.create_mcp_server = counting

    def tearDown(self):
        server_module.create_mcp_server = self._real
        server_module._REGISTRY = self._saved_registry

    def test_the_catalogue_reuses_the_registry_that_is_already_built(self):
        from continuum_mcp.agent.chat_tools import registry_with_platform
        from continuum_mcp.agent.mutations import NOT_OFFERED_TO_CLIENTS

        built = server_module.tool_registry()
        self.assertEqual(self.calls, 1, "the first read built the registry more than once")

        registry = registry_with_platform()
        self.assertEqual(self.calls, 1, "the chat catalogue built a second MCP server")

        offered = {tool.name for tool in built._tool_manager.list_tools()}
        names = set(registry.names())
        self.assertIn("model_call", names)
        self.assertIn("ping", names)
        # A tool a client must not be offered is not in the catalogue either.
        self.assertFalse(names & set(NOT_OFFERED_TO_CLIENTS))

    def test_a_second_catalogue_is_not_a_second_server(self):
        from continuum_mcp.agent.chat_tools import registry_with_platform

        server_module.tool_registry()
        registry_with_platform()
        registry_with_platform()
        self.assertEqual(self.calls, 1)


if __name__ == "__main__":       # pragma: no cover
    unittest.main()
