from __future__ import annotations

import json
import io
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class MCPProtocolTests(unittest.TestCase):
    def setUp(self):
        from continuum_mcp.server import MCPServer
        self.server = MCPServer()

    def initialize(self):
        response = self.server.handle({
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "independent-test-client", "version": "1.0"},  # version-literal: ok - MCP protocol version in a fixture
            },
        })
        self.assertEqual(response["result"]["protocolVersion"], "2025-11-25")
        self.server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def test_initialize_negotiates_supported_version(self):
        response = self.server.handle({
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-11-25", "capabilities": {},
                       "clientInfo": {"name": "test", "version": "1"}},
        })
        self.assertEqual(response["id"], 1)
        self.assertEqual(response["result"]["protocolVersion"], "2025-11-25")
        self.assertIn("tools", response["result"]["capabilities"])

    def test_rejects_operations_before_initialized(self):
        response = self.server.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        self.assertEqual(response["error"]["code"], -32002)

    def test_ping_request_is_allowed_before_initialized(self):
        response = self.server.handle({"jsonrpc": "2.0", "id": 22, "method": "ping"})
        self.assertEqual(response, {"jsonrpc": "2.0", "id": 22, "result": {}})

    def test_initialized_notification_before_initialize_does_not_open_server(self):
        self.server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"})
        response = self.server.handle({"jsonrpc": "2.0", "id": 23, "method": "tools/list"})
        self.assertEqual(response["error"]["code"], -32002)

    def test_initialized_notification_has_no_response(self):
        self.initialize()
        response = self.server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"})
        self.assertIsNone(response)

    def test_duplicate_initialize_is_rejected(self):
        self.server.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}})
        response = self.server.handle({"jsonrpc": "2.0", "id": 2, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}})
        self.assertEqual(response["error"]["code"], -32600)

    def test_tools_list_exposes_ping_and_discover_with_full_schemas(self):
        self.initialize()
        response = self.server.handle({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
        tools = response["result"]["tools"]
        self.assertEqual([tool["name"] for tool in tools], ["ping", "discover", "aps_auth_status"])
        discover = next(tool for tool in tools if tool["name"] == "discover")
        self.assertIn("inputSchema", discover)
        self.assertEqual(discover["inputSchema"]["properties"]["query"]["type"], "string")
        self.assertEqual(discover["inputSchema"]["properties"]["limit"]["type"], "integer")

    def test_ping_tool_round_trip(self):
        self.initialize()
        response = self.server.handle({
            "jsonrpc": "2.0", "id": 4, "method": "tools/call",
            "params": {"name": "ping", "arguments": {"message": "wire-test"}},
        })
        self.assertEqual(response["id"], 4)
        self.assertIn("wire-test", response["result"]["content"][0]["text"])
        self.assertFalse(response["result"]["isError"])

    def test_unknown_method_returns_method_not_found(self):
        self.initialize()
        response = self.server.handle({"jsonrpc": "2.0", "id": 5, "method": "made/up"})
        self.assertEqual(response["error"]["code"], -32601)

    def test_invalid_json_rpc_version_rejected(self):
        response = self.server.handle({"jsonrpc": "1.0", "id": 6, "method": "initialize"})
        self.assertEqual(response["error"]["code"], -32600)

    def test_stdio_subprocess_full_round_trip_and_clean_eof(self):
        messages = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                "protocolVersion": "2025-11-25", "capabilities": {},
                "clientInfo": {"name": "stdio-probe", "version": "1.0"}}},  # version-literal: ok - MCP protocol version in a fixture
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
                "name": "ping", "arguments": {"message": "subprocess-ok"}}},
        ]
        payload = "".join(json.dumps(item) + "\n" for item in messages)
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT)
        process = subprocess.run(
            [sys.executable, str(ROOT / "server.py")], input=payload, text=True,
            capture_output=True, cwd=ROOT, env=env, timeout=5,
        )
        self.assertEqual(process.returncode, 0, process.stderr)
        output_lines = [line for line in process.stdout.splitlines() if line.strip()]
        self.assertEqual(len(output_lines), 3)
        decoded = [json.loads(line) for line in output_lines]
        self.assertEqual(decoded[0]["id"], 1)
        self.assertEqual(decoded[1]["result"]["tools"][0]["name"], "ping")
        self.assertIn("subprocess-ok", decoded[2]["result"]["content"][0]["text"])
        self.assertEqual(process.stderr, "")

    def test_stdio_parse_error_is_json_rpc_error(self):
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT)
        process = subprocess.run(
            [sys.executable, str(ROOT / "server.py")], input="{bad json}\n", text=True,
            capture_output=True, cwd=ROOT, env=env, timeout=5,
        )
        self.assertEqual(process.returncode, 0)
        response = json.loads(process.stdout.strip())
        self.assertEqual(response["error"]["code"], -32700)


    def test_unknown_tool_name_is_invalid_params(self):
        self.initialize()
        response = self.server.handle({"jsonrpc": "2.0", "id": 31, "method": "tools/call",
                                       "params": {"name": "does-not-exist", "arguments": {}}})
        self.assertEqual(response["error"]["code"], -32602)
        self.assertIn("Unknown tool", response["error"]["message"])

    def test_unsupported_version_is_rejected_with_supported_versions(self):
        response = self.server.handle({"jsonrpc": "2.0", "id": 32, "method": "initialize",
                                       "params": {"protocolVersion": "2099-01-01"}})
        self.assertEqual(response["error"]["code"], -32602)
        self.assertEqual(response["error"]["data"]["requested"], "2099-01-01")
        self.assertIn("2025-11-25", response["error"]["data"]["supported"])

    def test_older_supported_version_is_negotiated(self):
        response = self.server.handle({"jsonrpc": "2.0", "id": 33, "method": "initialize",
                                       "params": {"protocolVersion": "2024-11-05"}})
        self.assertEqual(response["result"]["protocolVersion"], "2024-11-05")

    def test_initialize_missing_protocol_version(self):
        response = self.server.handle({"jsonrpc": "2.0", "id": 34, "method": "initialize", "params": {}})
        self.assertEqual(response["error"]["code"], -32602)
        self.assertIn("protocolVersion", response["error"]["message"])

    def test_initialize_non_dict_params(self):
        response = self.server.handle({"jsonrpc": "2.0", "id": 35, "method": "initialize", "params": []})
        self.assertEqual(response["error"]["code"], -32602)

    def test_tools_list_between_initialize_and_initialized_is_rejected(self):
        self.server.handle({"jsonrpc": "2.0", "id": 36, "method": "initialize",
                            "params": {"protocolVersion": "2025-11-25"}})
        response = self.server.handle({"jsonrpc": "2.0", "id": 37, "method": "tools/list"})
        self.assertEqual(response["error"]["code"], -32002)

    def test_non_object_top_level_json_is_invalid_request(self):
        response = self.server.handle([1, 2, 3])
        self.assertEqual(response["error"]["code"], -32600)

    def test_non_string_method_is_invalid_request(self):
        response = self.server.handle({"jsonrpc": "2.0", "id": 38, "method": 7})
        self.assertEqual(response["error"]["code"], -32600)

    def test_tools_call_non_dict_params(self):
        self.initialize()
        response = self.server.handle({"jsonrpc": "2.0", "id": 39, "method": "tools/call", "params": []})
        self.assertEqual(response["error"]["code"], -32602)

    def test_tools_call_non_dict_arguments(self):
        self.initialize()
        response = self.server.handle({"jsonrpc": "2.0", "id": 40, "method": "tools/call",
                                       "params": {"name": "ping", "arguments": []}})
        self.assertEqual(response["error"]["code"], -32602)

    def test_ping_rejects_wrong_argument_type(self):
        self.initialize()
        response = self.server.handle({"jsonrpc": "2.0", "id": 41, "method": "tools/call",
                                       "params": {"name": "ping", "arguments": {"message": 123}}})
        self.assertEqual(response["error"]["code"], -32602)
        self.assertIn("message", response["error"]["message"])
        self.assertIn("string", response["error"]["message"])

    def test_ping_rejects_additional_property(self):
        self.initialize()
        response = self.server.handle({"jsonrpc": "2.0", "id": 42, "method": "tools/call",
                                       "params": {"name": "ping", "arguments": {"bogus": "x"}}})
        self.assertEqual(response["error"]["code"], -32602)
        self.assertIn("bogus", response["error"]["message"])

    def test_oversized_message_is_rejected_and_server_survives(self):
        from continuum_mcp.server import MAX_MESSAGE_BYTES, run_stdio
        init = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                           "params": {"protocolVersion": "2025-11-25"}})
        initialized = json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"})
        listing = json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        source = io.StringIO("x" * (MAX_MESSAGE_BYTES + 10) + "\n" + init + "\n" +
                             initialized + "\n" + listing + "\n")
        sink = io.StringIO()
        self.assertEqual(run_stdio(source, sink), 0)
        responses = [json.loads(line) for line in sink.getvalue().splitlines()]
        self.assertEqual(responses[0]["error"]["code"], -32600)
        self.assertEqual(responses[-1]["result"]["tools"][0]["name"], "ping")

    def test_tool_exception_keeps_stdout_protocol_clean_and_logs_to_stderr(self):
        runner = r"""
import sys
from continuum_mcp.server import MCPServer, _configure_logging, run_stdio
MCPServer._ping = staticmethod(lambda arguments: (_ for _ in ()).throw(RuntimeError("intentional-test-failure")))
_configure_logging()
raise SystemExit(run_stdio())
"""
        payload = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                        "params": {"protocolVersion": "2025-11-25"}}),
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                        "params": {"name": "ping", "arguments": {"message": "boom"}}}),
        ]) + "\n"
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT)
        process = subprocess.run([sys.executable, "-c", runner], input=payload, text=True,
                                 capture_output=True, cwd=ROOT, env=env, timeout=5)
        self.assertEqual(process.returncode, 0)
        output_lines = process.stdout.splitlines()
        self.assertEqual(len(output_lines), 2)
        decoded = [json.loads(line) for line in output_lines]
        self.assertTrue(all(item.get("jsonrpc") == "2.0" for item in decoded))
        self.assertTrue(decoded[-1]["result"]["isError"])
        self.assertIn("Traceback", process.stderr)
        self.assertNotIn("Traceback", process.stdout)


    def _discover_call(self, arguments=None, request_id=70):
        if not self.server.initialized:
            self.initialize()
        params = {"name": "discover"}
        if arguments is not None:
            params["arguments"] = arguments
        return self.server.handle({"jsonrpc": "2.0", "id": request_id,
                                   "method": "tools/call", "params": params})

    def _discover_payload(self, response):
        return json.loads(response["result"]["content"][0]["text"])

    def test_discover_without_arguments_returns_names_only_and_no_schemas(self):
        response = self._discover_call()
        payload = self._discover_payload(response)
        self.assertEqual([tool["name"] for tool in payload["tools"]], ["ping", "discover", "aps_auth_status"])
        self.assertEqual(payload["total"], 3)
        self.assertTrue(all(set(tool) == {"name", "title", "description"} for tool in payload["tools"]))
        serialized_response = json.dumps(response, ensure_ascii=False)
        self.assertNotIn("inputSchema", serialized_response)
        self.assertNotIn("input_schema", serialized_response)

    def test_discover_query_ping_returns_only_ping_and_total(self):
        payload = self._discover_payload(self._discover_call({"query": "ping"}))
        self.assertEqual([tool["name"] for tool in payload["tools"]], ["ping"])
        self.assertEqual(payload["total"], 1)

    def test_discover_query_with_no_match_returns_empty_and_zero(self):
        payload = self._discover_payload(self._discover_call({"query": "zzz-no-match"}))
        self.assertEqual(payload, {"tools": [], "total": 0})

    def test_discover_empty_query_returns_all_tools(self):
        payload = self._discover_payload(self._discover_call({"query": ""}))
        self.assertEqual([tool["name"] for tool in payload["tools"]], ["ping", "discover", "aps_auth_status"])
        self.assertEqual(payload["total"], 3)

    def test_discover_query_is_case_insensitive(self):
        payload = self._discover_payload(self._discover_call({"query": "PING"}))
        self.assertEqual([tool["name"] for tool in payload["tools"]], ["ping"])

    def test_discover_query_matches_title_and_description(self):
        by_title = self._discover_payload(self._discover_call({"query": "Discover tools"}))
        self.assertEqual([tool["name"] for tool in by_title["tools"]], ["discover"])
        by_description = self._discover_payload(self._discover_call({"query": "case-insensitive substring"}))
        self.assertEqual([tool["name"] for tool in by_description["tools"]], ["discover"])

    def test_discover_limit_one_keeps_total_before_limit(self):
        payload = self._discover_payload(self._discover_call({"limit": 1}))
        self.assertEqual(len(payload["tools"]), 1)
        self.assertEqual(payload["total"], 3)

    def test_discover_limit_zero_is_invalid_params(self):
        response = self._discover_call({"limit": 0})
        self.assertEqual(response["error"]["code"], -32602)
        self.assertIn("limit", response["error"]["message"])

    def test_discover_negative_limit_is_invalid_params(self):
        response = self._discover_call({"limit": -5})
        self.assertEqual(response["error"]["code"], -32602)
        self.assertIn("limit", response["error"]["message"])

    def test_discover_limit_above_100_is_clamped_using_over_100_test_tools(self):
        from continuum_mcp.server import MCPServer
        for index in range(105):
            tool = {"name": f"temporary-{index}", "title": f"Temporary {index}",
                    "description": "Temporary test catalogue entry", "inputSchema": {
                        "type": "object", "properties": {}, "additionalProperties": False}}
            self.server._tools[tool["name"]] = (tool, lambda arguments: {"content": [], "isError": False})
        response = self._discover_call({"limit": 500})
        payload = self._discover_payload(response)
        self.assertEqual(payload["total"], 108)
        self.assertEqual(len(payload["tools"]), 100)
        self.assertEqual(MCPServer._clamp_discover_limit(500), 100)

    def test_discover_wrong_query_type_is_invalid_params_and_names_query(self):
        response = self._discover_call({"query": 123})
        self.assertEqual(response["error"]["code"], -32602)
        self.assertIn("query", response["error"]["message"])

    def test_discover_extra_property_is_invalid_params_and_names_property(self):
        response = self._discover_call({"unexpected": True})
        self.assertEqual(response["error"]["code"], -32602)
        self.assertIn("unexpected", response["error"]["message"])

    def test_discover_wrong_limit_type_is_invalid_params_and_names_limit(self):
        response = self._discover_call({"limit": "ten"})
        self.assertEqual(response["error"]["code"], -32602)
        self.assertIn("limit", response["error"]["message"])

    def test_raw_stdio_client_can_discover_then_call_ping_without_tools_list(self):
        messages = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                "protocolVersion": "2025-11-25", "capabilities": {},
                "clientInfo": {"name": "step2-discovery-stdio-client", "version": "1.0"}}},  # version-literal: ok - MCP protocol version in a fixture
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
                "name": "discover", "arguments": {}}},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
                "name": "ping", "arguments": {"message": "step2-real-client"}}},
        ]
        payload = "".join(json.dumps(item) + "\n" for item in messages)
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT)
        process = subprocess.run([sys.executable, str(ROOT / "server.py")], input=payload,
                                 text=True, capture_output=True, cwd=ROOT, env=env, timeout=5)
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(process.stderr, "")
        decoded = [json.loads(line) for line in process.stdout.splitlines()]
        self.assertEqual([item["id"] for item in decoded], [1, 2, 3])
        discovered = json.loads(decoded[1]["result"]["content"][0]["text"])
        self.assertEqual([item["name"] for item in discovered["tools"]], ["ping", "discover", "aps_auth_status"])
        self.assertIn("step2-real-client", decoded[2]["result"]["content"][0]["text"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
