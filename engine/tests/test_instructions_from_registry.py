"""The instructions a client receives describe the tools it is offered, and a failure is logged.

They were built twice: once from the manual `_TOOL_NAMES` list when the server was constructed,
then again from the registry at the end. Two answers to one question, and the first could name a
tool the second had removed. Now they are set once, from the registry, and if that cannot happen
the run log says so instead of the client silently receiving the older list.
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp import instructions as instructions_module
from continuum_mcp import server as server_module


class InstructionsFromRegistryTests(unittest.TestCase):
    def setUp(self):
        self._saved = server_module._REGISTRY
        self._saved_key = server_module._REGISTRY_KEY
        server_module._REGISTRY = None
        server_module._REGISTRY_KEY = None
        self.addCleanup(self._restore)

    def _restore(self):
        server_module._REGISTRY = self._saved
        server_module._REGISTRY_KEY = self._saved_key

    def test_every_offered_tool_lands_in_a_group_the_client_is_told_about(self):
        """The instructions name groups, not all 100 tools: `discover` lists the rest.

        So the parity that matters is the grouping: every offered tool must fall into a group
        whose description the text carries, and no tool may land in "core" - "discovery and
        health" - by falling through the prefix table.
        """
        from continuum_mcp.instructions import GROUPS, group_of

        mcp = server_module.tool_registry()
        offered = [tool.name for tool in mcp._tool_manager.list_tools()]
        text = mcp._mcp_server.instructions or ""
        groups = {group_of(name) for name in offered}
        undescribed = [group for group in groups if GROUPS.get(group, "other tools") not in text]
        self.assertEqual(undescribed, [], f"a group with tools has no line in the instructions: {undescribed}")
        core = sorted(name for name in offered if group_of(name) == "core")
        # No tool lands in "core" by falling through the prefix table any more: `discover` and
        # `ping` are named as system tools now, which is what they are. The list stays in the
        # assertion so a new tool that falls through is caught by name, not by count.
        self.assertEqual(core, [],
                         f"a tool fell through to 'core' and is described as discovery: {core}")
        self.assertIn("discover", text, "the instructions do not say how to list every tool")

    def test_no_removed_tool_is_named(self):
        from continuum_mcp.agent.mutations import NOT_OFFERED_TO_CLIENTS

        mcp = server_module.tool_registry()
        text = mcp._mcp_server.instructions or ""
        named = [name for name in NOT_OFFERED_TO_CLIENTS if name in text]
        self.assertEqual(named, [], f"the instructions name a tool no client is offered: {named}")

    def test_a_failed_rebuild_is_a_row_in_the_run_log(self):
        from continuum_mcp.config import settings
        from continuum_mcp.security.runlog import RunLog

        def refuse(*_args, **_kwargs):
            raise RuntimeError("the registry could not be listed")

        with tempfile.TemporaryDirectory() as tmp:
            settings.run_log_dir = Path(tmp) / "runlog"
            log = RunLog(Path(tmp) / "runlog")
            original = instructions_module.build_instructions
            instructions_module.build_instructions = refuse
            try:
                server_module.create_mcp_server()
            finally:
                instructions_module.build_instructions = original
            events = [row.get("event") for row in log.read(limit=50)]
            self.assertIn("instructions_rebuild_failed", events)


if __name__ == "__main__":       # pragma: no cover
    unittest.main()
