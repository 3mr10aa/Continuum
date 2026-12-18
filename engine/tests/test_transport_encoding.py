"""The transport speaks UTF-8, whatever the console's code page is.

The product answers in Arabic. On a Windows console whose code page is not UTF-8, the stdio
transport wrote `ensure_ascii=False` JSON to a cp1252 stream: the first Arabic character raised
UnicodeEncodeError, the response never left, and the server died with it. Escaping to ASCII would
avoid the crash and break every non-Latin answer that works today, so the stream is changed rather
than the text.

The console's encoding is reproduced here with PYTHONIOENCODING and a cp1252 text wrapper, which
is the same condition without the machine.
"""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from continuum_mcp.legacy_protocol import _Utf8Sink, force_utf8, run_stdio  # noqa: E402

ARABIC = "الملف اتقرأ، والنتيجة جاهزة"


def _cp1252_stream():
    """A text stream that cannot encode Arabic, the way a Windows console cannot."""
    return io.TextIOWrapper(io.BytesIO(), encoding="cp1252", newline="\n")


def _request(message: str = "ping") -> str:
    """The MCP lifecycle a shell performs before it can call a tool."""
    lines = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"protocolVersion": "2025-11-25", "capabilities": {},
                    "clientInfo": {"name": "encoding-probe", "version": "1.0"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
         "params": {"name": "ping", "arguments": {"message": message}}},
    ]
    return "".join(json.dumps(line) + "\n" for line in lines)


class ForceUtf8Tests(unittest.TestCase):
    def test_a_stream_that_can_be_reconfigured_is_reconfigured(self):
        stream = _cp1252_stream()
        failed = force_utf8((("stdout", stream),))
        self.assertEqual(failed, [])
        self.assertEqual(stream.encoding.lower().replace("-", ""), "utf8")

    def test_a_stream_that_cannot_be_reconfigured_is_named(self):
        class Opaque:
            def write(self, _text):
                return 0

        failed = force_utf8((("stdout", Opaque()),))
        self.assertEqual(failed, ["stdout"], "a stream that cannot be reconfigured was not named")


class TransportTests(unittest.TestCase):
    def test_arabic_survives_a_cp1252_console(self):
        """The failure itself: before the fix this raised UnicodeEncodeError and wrote nothing."""
        out = _cp1252_stream()
        saved = sys.stdout
        sys.stdout = out
        try:
            run_stdio(io.StringIO(_request(ARABIC)))
        finally:
            sys.stdout = saved
        raw = out.buffer.getvalue()
        self.assertTrue(raw, "nothing was written")
        response = json.loads(raw.decode("utf-8").splitlines()[-1])
        self.assertIn(ARABIC, response["result"]["content"][0]["text"])

    def test_a_sink_that_cannot_be_reconfigured_still_delivers_the_answer(self):
        """No reconfigure and no byte stream behind it: escape rather than die."""
        written = []

        class ConsoleLike:
            def write(self, text):
                # A cp1252 console: Arabic is what it refuses.
                text.encode("cp1252")
                written.append(text)
                return len(text)

            def flush(self):
                pass

        run_stdio(io.StringIO(_request(ARABIC)), _Utf8Sink(ConsoleLike()))
        self.assertEqual(len(written), 2, "the transport died instead of answering")
        response = json.loads(written[-1])
        self.assertIn(ARABIC, response["result"]["content"][0]["text"],
                      "the escaped answer does not decode back to the same text")


class ConsoleEntryPointTests(unittest.TestCase):
    """The process the shell actually launches, with a console that is not UTF-8."""

    @staticmethod
    def _frame(lines, want_id):
        """The response to one request, found by its id rather than by its position.

        The transport answers in order on both entry points here, but a test that reads "the last
        line" fails on the day a line is added or a frame is answered late, and then it reads as a
        transport bug. The contract is that the frame with this id is present and carries the
        answer - not that it is last.
        """
        for line in lines:
            try:
                frame = json.loads(line)
            except json.JSONDecodeError:
                continue
            if frame.get("id") == want_id:
                return frame
        raise AssertionError(f"no response to id {want_id} on stdout: {lines!r}")

    def _run(self, script, payload):
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT)
        env["PYTHONIOENCODING"] = "cp1252"
        env["PYTHONUTF8"] = "0"
        env["CONTINUUM_API"] = "0"
        return subprocess.run([sys.executable, str(script)], input=payload.encode("utf-8"),
                              capture_output=True, env=env, cwd=ROOT, timeout=20)

    def test_server_py_answers_arabic_on_a_cp1252_console(self):
        process = self._run(ROOT / "server.py", _request(ARABIC))
        self.assertEqual(process.returncode, 0, process.stderr.decode("utf-8", "replace"))
        lines = [line for line in process.stdout.decode("utf-8").splitlines() if line.strip()]
        response = self._frame(lines, 2)
        self.assertIn("result", response, response)
        self.assertIn(ARABIC, response["result"]["content"][0]["text"])
        self.assertNotIn(b"UnicodeEncodeError", process.stderr)

    def test_the_module_entry_point_answers_arabic_on_a_cp1252_console(self):
        """`python -m continuum_mcp`, which is the other way the shell starts this."""
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT)
        env["PYTHONIOENCODING"] = "cp1252"
        env["PYTHONUTF8"] = "0"
        env["CONTINUUM_API"] = "0"
        process = subprocess.run([sys.executable, "-m", "continuum_mcp"],
                                 input=_request(ARABIC).encode("utf-8"),
                                 capture_output=True, env=env, cwd=str(ROOT), timeout=20)
        self.assertEqual(process.returncode, 0, process.stderr.decode("utf-8", "replace"))
        lines = [line for line in process.stdout.decode("utf-8").splitlines() if line.strip()]
        response = self._frame(lines, 2)
        self.assertIn("result", response, response)
        self.assertIn(ARABIC, response["result"]["content"][0]["text"])


class StdoutIsOnlyProtocolTests(unittest.TestCase):
    """Nothing but JSON may reach stdout once the stdio transport owns it."""

    def test_the_first_thing_on_stdout_is_a_json_frame(self):
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT)
        process = subprocess.run([sys.executable, str(ROOT / "server.py")],
                                 input=_request(ARABIC).encode("utf-8"),
                                 capture_output=True, env=env, cwd=str(ROOT), timeout=20)
        self.assertEqual(process.returncode, 0, process.stderr.decode("utf-8", "replace"))
        lines = [line for line in process.stdout.decode("utf-8").splitlines() if line.strip()]
        self.assertTrue(lines, "the transport wrote nothing")
        for number, line in enumerate(lines, 1):
            try:
                json.loads(line)
            except json.JSONDecodeError:
                self.fail(f"stdout line {number} is not a JSON-RPC frame: {line[:120]!r}")

    def test_the_api_banner_goes_to_stderr_when_stdio_runs(self):
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT)
        process = subprocess.run([sys.executable, str(ROOT / "server.py")],
                                 input=b"", capture_output=True, env=env, cwd=str(ROOT), timeout=20)
        self.assertEqual(process.returncode, 0, process.stderr.decode("utf-8", "replace"))
        self.assertEqual(process.stdout.strip(), b"",
                         f"stdout carried something other than protocol: {process.stdout[:200]!r}")
        # The banner is informational, and whether the API starts in this environment is not what
        # this test is about; what it must never do is appear on the protocol channel.
        self.assertNotIn(b"CONTINUUM API on", process.stdout)


if __name__ == "__main__":       # pragma: no cover
    unittest.main()
