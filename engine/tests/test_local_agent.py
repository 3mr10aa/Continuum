import json
import unittest
import httpx
from continuum_mcp.agent.local_model import LocalModelAgent
from continuum_mcp.agent.registry import ToolRegistry, ToolSpec
from continuum_mcp.exceptions import ConfigurationError

class LocalAgentTests(unittest.IsolatedAsyncioTestCase):
    async def test_loopback_endpoint_is_required(self):
        registry=ToolRegistry()
        with self.assertRaises(ConfigurationError): LocalModelAgent(registry,"test-model","https://example.com")
        with self.assertRaises(ConfigurationError): LocalModelAgent(registry,"test-model","http://192.168.1.10:11434")

    async def test_tool_call_round_trip_with_mocked_local_model(self):
        registry=ToolRegistry()
        registry.register(ToolSpec("workspace_read",lambda path:"contents:"+path,description="Read a workspace file",input_schema={"type":"object","properties":{"path":{"type":"string"}},"required":["path"],"additionalProperties":False}))
        agent=LocalModelAgent(registry,"test-model")
        replies=[
            {"message":{"role":"assistant","content":"","tool_calls":[{"function":{"name":"workspace_read","arguments":{"path":"notes.txt"}}}]}},
            {"message":{"role":"assistant","content":"I read the file successfully.","tool_calls":[]}},
        ]
        async def handler(request):
            body=json.loads(request.content)
            self.assertEqual(body["model"],"test-model")
            return httpx.Response(200,json=replies.pop(0))
        await agent.http.aclose()
        agent.http=httpx.AsyncClient(transport=httpx.MockTransport(handler),base_url="http://127.0.0.1:11434")
        try:
            result=await agent.run("Read notes.txt")
            self.assertEqual(result["status"],"completed")
            self.assertIn("successfully",result["answer"])
            self.assertEqual(result["tool_calls"][0]["tool"],"workspace_read")
        finally: await agent.aclose()

if __name__=="__main__":unittest.main()
