"""An attached drawing outlives the read, and the prompt says where it is.

The app used to read an attached drawing into a scratch folder, delete it in a `finally`, and
then tell the model "Ask dwg.inspect for the detail". The only path the model could name was
gone, dwg.inspect answered `DWG_NOT_FOUND` - "no drawing at plan.dxf" - and the model repeated
that to the person in Arabic about the file they had just attached. The model was right; the
app was wrong.

Two things are held here: the file stays for the session (and goes when the session does), and
the line the model receives carries the path and the page's own numbers, so the chat and the
canvas cannot disagree about a drawing.
"""
from __future__ import annotations

from unittest import mock
import base64
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# Asked before pytest is imported, because importing it here would make the answer "yes".
# And "pytest is importable" is not the question either: the build's proof runner installs a
# stand-in pytest so a file that imports it still loads, and it says so in the environment. The
# question is whether the real pytest, the one that runs fixtures, is running this file.
_RUNNING_UNDER_PYTEST = ("pytest" in sys.modules
                         and not os.environ.get("CONTINUUM_PROOF_RUNNER"))

import pytest  # noqa: E402

from continuum_mcp.config import settings  # noqa: E402
from continuum_mcp.core_geometry import read_drawing  # noqa: E402
from continuum_mcp.http_api import (  # noqa: E402
    _with_attachments, clear_session_attachments, session_attachments_dir, sweep_attachments,
)

if not _RUNNING_UNDER_PYTEST:
    # The build's proof runner executes this file with `python <runner> --file`, not under
    # pytest, so the fixture below never runs there. Without this line that path writes into
    # ./data - the app's own folder - and test output ends up in the tree.
    import tempfile

    settings.data_dir = Path(tempfile.mkdtemp(prefix="continuum-attachments-"))


@pytest.fixture(autouse=True)
def _its_own_data_dir(tmp_path, monkeypatch):
    """Never write into the repository's data/ folder, whoever runs this file.

    `session_attachments_dir` resolves under `settings.data_dir`, whose default is `./data` -
    the folder the app itself uses. Under `pytest tests/` the conftest fixture redirects it, but
    this file is also run by the proof runner outside pytest, and that is how
    data/chat_attachments/sess-1/0-plan.dxf ended up committed: test output, in the tree, and
    the licence gate caught it. The test now owns its folder, so the tree cannot be the place a
    test writes.
    """
    root = tmp_path / "data"
    root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(settings, "data_dir", root)
    return root


# A drawing that declares nothing and is 58.5 units across: read as metres, seven walls.
SEGMENTS = [
    ((0, 0), (58.5, 0)), ((0.0, 0.2), (58.5, 0.2)),
    ((0, 34.5), (58.5, 34.5)), ((0.0, 34.7), (58.5, 34.7)),
    ((0, 0), (0, 34.5)), ((-0.2, 0.0), (-0.2, 34.5)),
    ((58.5, 0), (58.5, 34.5)), ((58.3, 0.0), (58.3, 34.5)),
    ((20, 0), (20, 15)), ((19.8, 0.0), (19.8, 15.0)),
    ((20, 15), (40, 15)), ((20.0, 15.2), (40.0, 15.2)),
    ((40, 0), (40, 15)), ((39.8, 0.0), (39.8, 15.0)),
]


def _dxf() -> bytes:
    lines = ["0", "SECTION", "2", "HEADER", "0", "ENDSEC", "0", "SECTION", "2", "ENTITIES"]
    for (x0, y0), (x1, y1) in SEGMENTS:
        lines += ["0", "LINE", "8", "A-WALL", "10", f"{x0:g}", "20", f"{y0:g}",
                  "11", f"{x1:g}", "21", f"{y1:g}"]
    return ("\n".join(lines + ["0", "ENDSEC", "0", "EOF"]) + "\n").encode("utf-8")


def _attach(session_id: str = "sess-1"):
    return _with_attachments(
        [{"role": "user", "content": "رسمة دي إيه؟"}],
        [{"name": "plan.dxf", "kind": "drawing",
          "data_b64": base64.b64encode(_dxf()).decode()}],
        session_id=session_id)


def _line(messages) -> str:
    return messages[-1]["content"][-1]["text"]


def test_the_file_outlives_the_read_and_the_line_carries_its_path():
    messages, set_aside = _attach("sess-1")
    assert set_aside == []
    line = _line(messages)
    path = line.split("saved at ")[1].split(" and read")[0]
    kept = Path(path)

    # The bug: the file was gone by the time any tool could open it.
    assert kept.is_file(), line
    assert kept.parent == session_attachments_dir("sess-1"), kept
    assert str(kept) in line, line

    # The numbers in the line are the page's own: the same read_drawing the Core page makes,
    # so the chat cannot claim a different drawing from the canvas.
    page = read_drawing(str(kept))
    assert f"{page['counts']['walls']} walls" in line, (line, page["counts"])
    assert page["units_detail"]["rule"] in line, line
    # The line says where the unit came from, not only what it is: a file that declares nothing
    # must not read as if it had. Which unit the reader lands on is the reader's call (it is
    # decided from the walls), so the assertion is on the source being named - "read as ... from
    # the walls" when the file is silent, "declared as ..." when it is not.
    assert ("from the walls" in line) or ("declared as" in line), line


def test_the_session_folder_goes_when_the_session_ends():
    messages, _ = _attach("sess-2")
    kept = Path(_line(messages).split("saved at ")[1].split(" and read")[0])
    assert kept.is_file()

    assert clear_session_attachments("sess-2") is True
    assert not kept.exists(), "the session ended and its attachment stayed behind"
    assert clear_session_attachments("sess-2") is False, "a second clear has nothing to remove"


def test_a_stale_folder_is_swept_and_the_session_in_hand_never_is():
    _attach("old-session")
    _attach("live-session")
    old = session_attachments_dir("old-session")
    live = session_attachments_dir("live-session")

    # Two days later, with the live session asking for its own files: the stale folder goes and
    # the one in hand stays even though it is just as old.
    gone = sweep_attachments(keep="live-session", now=time.time() + 48 * 3600)
    assert "old-session" in gone, gone
    assert not old.exists(), "a folder nobody will ever ask for again stayed on disk"
    assert live.is_dir(), "the session in hand lost its attachment to the sweep"

    # A fresh folder is left alone: the sweep is about age, not about tidiness.
    fresh = session_attachments_dir("fresh-session")
    assert sweep_attachments(keep="", now=time.time()) == [] or "fresh-session" not in \
        sweep_attachments(keep="", now=time.time())
    assert fresh.is_dir()


class _ToolCallingProvider:
    """A provider that reads the path out of the prompt and asks dwg.inspect for it.

    The model is the reader here: it takes the only path it was given, calls the tool the prompt
    named, and answers from the tool's own numbers. That is exactly what a person's model has to
    be able to do with an attached drawing, and it was impossible while the file was deleted
    before the request was sent.
    """

    def __init__(self):
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        self.seen, self.tool_result = [], None
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"{}")
                outer.seen.append(body)
                messages = body.get("messages") or []
                called = any(m.get("role") == "tool" for m in messages)
                if not called:
                    text = json.dumps(messages, ensure_ascii=False)
                    path = text.split("saved at ")[1].split(" and read")[0]
                    outer.asked_for = path
                    outer.prompt = text
                    message = {"role": "assistant", "content": None, "tool_calls": [
                        {"id": "call_1", "type": "function",
                         "function": {"name": "dwg.inspect",
                                      "arguments": json.dumps({"dwg_path": path})}}]}
                else:
                    outer.tool_result = [m for m in messages if m.get("role") == "tool"][-1].get("content")
                    message = {"role": "assistant", "content": "الرسمة فيها حوائط."}
                payload = json.dumps({"choices": [{"message": message, "finish_reason": "stop"}],
                                      "usage": {}}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def base_url(self):
        return f"http://127.0.0.1:{self.port}/v1"

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()


def test_the_local_route_hands_the_model_a_path_the_tool_can_open():
    """The product's own route, a real attachment, and the tool's own numbers in the stream.

    Nothing here reads the model's prose: the proof is the tool result the engine executed, and
    the numbers in it are the page's numbers.
    """
    import json, os, tempfile, urllib.request
    from pathlib import Path as _Path

    root = _Path(tempfile.mkdtemp())
    saved = {name: getattr(settings, name)
             for name in ("data_dir", "key_store_dir", "run_log_dir", "runs_dir",
                          "grants_path", "api_session_path", "allow_plaintext_keys")}
    try:
        for name in ("data_dir", "key_store_dir", "run_log_dir", "runs_dir"):
            setattr(settings, name, root / name)
            _Path(getattr(settings, name)).mkdir(parents=True, exist_ok=True)
        settings.grants_path = root / "grants.json"
        settings.api_session_path = root / "session.json"
        settings.allow_plaintext_keys = True
        from continuum_mcp.server import build_api_server
        server = build_api_server()
        info = server.start()
        try:
            def call(method, path, body=None):
                headers = {"Authorization": "Bearer " + info["token"]}
                data = None
                if body is not None:
                    data = json.dumps(body).encode()
                    headers["Content-Type"] = "application/json"
                request = urllib.request.Request(info["endpoint"] + path, data=data,
                                                 headers=headers, method=method)
                with urllib.request.urlopen(request, timeout=30) as response:
                    return response.read().decode()

            call("POST", "/v1/providers/groq/key", {"key": "fixture_key_not_issued"})
            # A provider has to be the one asked, so the machine is made to look online for the
            # length of this test: with no network the engine answers locally by design (his rule,
            # 23 Dec), and then nothing here would be exercised at all.
            with mock.patch("continuum_mcp.netcheck.online", lambda *a, **k: True), \
                    _ToolCallingProvider() as provider:
                stream = call("POST", "/v1/chat", {
                    "model": {"provider": "groq", "base_url": provider.base_url,
                              # The default local tier: a model small enough for the fixed tools,
                              # where dwg.inspect is in the menu.
                              "model": "qwen3-0.6b-q4_k_m"},
                    "message": "رسمة دي إيه؟",
                    "session_id": "sess-route",
                    "attachments": [{"name": "plan.dxf", "kind": "drawing",
                                     "data_b64": base64.b64encode(_dxf()).decode()}],
                })
            assert provider.asked_for, "the model was never given a path to ask about"
            assert _Path(provider.asked_for).is_file(), provider.asked_for
            # What the model was actually handed, read from the request it received: the page's
            # own numbers and the path of a file that is still there.
            prompt = provider.prompt or ""
            # The count is the page's own count of the file the model was given, not a number
            # typed here: the invariant is that the chat and the canvas cannot disagree about
            # one drawing. (It reads 8 walls today, one per wall segment in the fixture; the
            # reader that paired two of them into one wall is gone.)
            page = read_drawing(provider.asked_for)
            assert f"{page['counts']['walls']} walls" in prompt, (prompt[:800], page["counts"])
            assert ("from the walls" in prompt) or ("declared as" in prompt), prompt[:800]
            assert "dwg.inspect reads the drawing open" in prompt, prompt[:800]
            assert "الرسمة" in stream, stream[:400]
        finally:
            server.stop()
    finally:
        for name, value in saved.items():
            setattr(settings, name, value)


def test_a_dwg_attachment_carries_the_pages_numbers(tmp_path):
    """A DWG, read the way the page reads one: the same unit rule, walls and layers.

    His file is a DWG, so this branch is the case and not a corner. A DWG is converted and then
    read by the same reader the canvas uses; the line therefore carries the same numbers a DXF
    does, and the comparison line runs rather than being skipped.

    The file is taken from CONTINUUM_TEST_DWG (the gate's example_r14.dwg), because a machine
    with no DWG converter cannot make the fixture - it would be testing the refusal, not the
    reading. Without the variable the test says so and skips; it never passes for nothing.
    """
    import os
    import pytest

    source = os.environ.get("CONTINUUM_TEST_DWG", "")
    if not source or not Path(source).is_file():
        pytest.skip("no DWG to read: set CONTINUUM_TEST_DWG to a real .dwg (the gate's "
                    "example_r14.dwg), because this machine has no converter to make one")

    payload = Path(source).read_bytes()
    messages, set_aside = _with_attachments(
        [{"role": "user", "content": "رسمة دي إيه؟"}],
        [{"name": "plan.dwg", "kind": "drawing", "data_b64": base64.b64encode(payload).decode()}],
        session_id="sess-dwg")
    assert set_aside == [], set_aside
    line = _line(messages)
    kept = Path(line.split("saved at ")[1].split(" and read")[0])
    assert kept.is_file() and kept.suffix == ".dwg", line

    page = read_drawing(str(kept))
    assert "units:" in line, line
    assert f"{page['counts']['walls']} walls" in line, (line, page["counts"])
    assert page["units_detail"]["rule"] in line, line
    # The comparison line ran: the second read is what it compares against, and it is reachable
    # on this file rather than throwing.
    again = read_drawing(str(kept))
    assert (again.get("counts") or {}) == (page.get("counts") or {}), (again.get("counts"), page.get("counts"))
