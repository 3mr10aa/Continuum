import tempfile
import unittest
from pathlib import Path

from continuum_mcp.knowledge.chunking import chunk_text
from continuum_mcp.filesystem.workspace import Workspace
from continuum_mcp.agent.registry import ToolRegistry, ToolSpec
from continuum_mcp.agent.orchestrator import AgentOrchestrator
from continuum_mcp.models import AgentToolCall
from continuum_mcp.exceptions import PolicyDenied, ApprovalRequired

class ChunkingTests(unittest.TestCase):
    def test_empty_and_content(self):
        self.assertEqual(chunk_text("  "), [])
        chunks=chunk_text("alpha beta gamma delta",chunk_size=12,overlap=3)
        self.assertGreater(len(chunks),1)
        self.assertTrue(all(chunks))
    def test_invalid_overlap(self):
        with self.assertRaises(ValueError): chunk_text("x",chunk_size=3,overlap=3)

class WorkspaceTests(unittest.TestCase):
    def test_read_and_write_new_file(self):
        with tempfile.TemporaryDirectory() as d:
            ws=Workspace([Path(d)],allow_writes=True)
            ws.write_text("out.txt","hello")
            self.assertEqual(ws.read_text("out.txt"),"hello")
    def test_parent_traversal_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            ws=Workspace([Path(d)])
            with self.assertRaises(PolicyDenied): ws.resolve("../outside.txt")
    def test_absolute_path_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            ws=Workspace([Path(d)])
            with self.assertRaises(PolicyDenied): ws.resolve(str(Path(d)/"x"))
    def test_overwrite_rejected_even_if_write_enabled(self):
        with tempfile.TemporaryDirectory() as d:
            ws=Workspace([Path(d)],allow_writes=True)
            ws.write_text("x.txt","one")
            with self.assertRaises(ApprovalRequired): ws.write_text("x.txt","two",approved=True)

class AgentTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_registered_tools_execute(self):
        registry=ToolRegistry(); registry.register(ToolSpec("echo",lambda text:text))
        agent=AgentOrchestrator(registry,max_steps=2)
        result=await agent.run_plan([AgentToolCall(tool_name="echo",arguments={"text":"ok"})])
        self.assertEqual(result["results"][0]["result"],"ok")
        with self.assertRaises(PolicyDenied): await agent.run_plan([{"tool_name":"shell","arguments":{}}])
    async def test_step_budget(self):
        registry=ToolRegistry(); registry.register(ToolSpec("echo",lambda:1))
        agent=AgentOrchestrator(registry,max_steps=1)
        with self.assertRaises(ValueError): await agent.run_plan([{"tool_name":"echo"},{"tool_name":"echo"}])

if __name__=="__main__": unittest.main()
