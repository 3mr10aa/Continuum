"""An intermittent ConnectError is retried before it reaches the person.

He reported this from a real chat: "compare normal and reinforced concrete in a table" came
back as `ModelCallError: groq/allam-2-7b stream failed: ConnectError`, while the message
before it had gone through. The transport was fine a second later, so the app should have
asked again rather than showing him a failure he could do nothing about.

Two things have to hold, and the second is what stops the first from being a bug: a failure
before any text has gone out is retried, and a failure after text has gone out is not - a
retry there would print the reply twice.
"""
import httpx
import pytest

from continuum_mcp.security import model_call as mc


class _Keystore:
    """Only reached if api_key is None; every call here passes one."""

    def load(self, provider):  # pragma: no cover
        return "k"


class _Resp:
    status_code = 200
    headers = {"content-type": "text/event-stream"}

    def __init__(self, lines):
        self._lines = lines

    def iter_lines(self):
        yield from self._lines


class _Ctx:
    def __init__(self, lines):
        self._lines = lines

    def __enter__(self):
        return _Resp(self._lines)

    def __exit__(self, *exc):
        return False


GOOD = ['data: {"choices":[{"delta":{"content":"تم"}}]}', "data: [DONE]"]


class _ClientFailsThenWorks:
    """Two socket failures, then a stream that answers."""

    attempts = 0

    def __init__(self, *a, **k):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def stream(self, *a, **k):
        type(self).attempts += 1
        if type(self).attempts <= 2:
            raise httpx.ConnectError("connection refused")
        return _Ctx(GOOD)


class _ClientFailsMidStream:
    """Answers one piece, then the socket drops."""

    attempts = 0

    def __init__(self, *a, **k):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def stream(self, *a, **k):
        type(self).attempts += 1
        return _Ctx(_drops_after_one_piece())


def _drops_after_one_piece():
    yield 'data: {"choices":[{"delta":{"content":"تم"}}]}'
    raise httpx.ConnectError("connection reset by peer")


def _run(monkeypatch, client):
    client.attempts = 0
    # The module imports httpx inside the method, so the patch goes on the real module.
    monkeypatch.setattr(httpx, "Client", client)
    # The wait is the point in production and noise in a test.
    monkeypatch.setattr(mc.time, "sleep", lambda seconds: None)
    runlog = []
    call = mc.ModelCaller(_Keystore(), runlog)
    events = list(call.stream(provider="groq", base_url="https://example.invalid",
                              model="allam-2-7b", messages=[{"role": "user", "content": "قارن"}],
                              api_key="k", purpose="chat"))
    return events, runlog


def test_a_connect_error_before_any_text_is_retried_and_the_answer_arrives(monkeypatch):
    events, runlog = _run(monkeypatch, _ClientFailsThenWorks)

    deltas = [payload for kind, payload in events if kind == "delta"]
    finish = [payload for kind, payload in events if kind == "finish"][0]

    assert deltas == ["تم"]
    assert finish["answered"] is True
    assert _ClientFailsThenWorks.attempts == mc.STREAM_ATTEMPTS
    retries = [row for row in runlog if row.get("event") == "model_call_retry"]
    assert len(retries) == mc.STREAM_ATTEMPTS - 1
    assert [row["attempt"] for row in retries] == [1, 2]
    assert all(row["error"] == "ConnectError" for row in retries)


def test_a_connect_error_after_text_has_gone_out_is_not_retried(monkeypatch):
    with pytest.raises(mc.ModelCallError) as raised:
        _run(monkeypatch, _ClientFailsMidStream)

    assert "ConnectError" in str(raised.value)
    # One attempt only: the piece that already reached the screen cannot be taken back, so a
    # second attempt would print the same words twice.
    assert _ClientFailsMidStream.attempts == 1


class _RefusesStreamOptionsThenWorks:
    """A server that answers 400 saying it does not know stream_options, then streams.

    Asking for token counts must never cost the answer: the field is dropped, the refusal is
    logged, and the same request goes again.
    """

    payloads = []

    def __init__(self, *_a, **_kw):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def stream(self, _method, _url, headers=None, json=None):
        _RefusesStreamOptionsThenWorks.payloads.append(dict(json or {}))
        if "stream_options" in (json or {}):
            return _Bad()
        return _Ctx(GOOD)


class _BadResp:
    status_code = 400
    headers = {"content-type": "application/json"}

    def read(self):
        return b'{"error":{"message":"unknown field stream_options"}}'


class _Bad:
    status_code = 400
    headers = {"content-type": "application/json"}

    def read(self):
        return b'{"error":{"message":"unknown field stream_options"}}'

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


def test_a_server_that_refuses_stream_options_still_answers(tmp_path, monkeypatch):
    from continuum_mcp.security import RunLog
    _RefusesStreamOptionsThenWorks.payloads = []
    monkeypatch.setattr(httpx, "Client", _RefusesStreamOptionsThenWorks)
    log = RunLog(tmp_path / "runlog")
    caller = mc.ModelCaller(_Keystore(), log)
    frames = list(caller.stream(provider="groq", base_url="http://127.0.0.1:9/v1", model="m",
                                messages=[{"role": "user", "content": "hi"}], keyless=True,
                                api_key="k"))
    assert any(kind == "delta" for kind, _ in frames), frames
    first, second = _RefusesStreamOptionsThenWorks.payloads[:2]
    assert "stream_options" in first
    assert "stream_options" not in second, "the field was sent again after being refused"
    assert any(row.get("event") == "stream_options_refused" for row in log.read()), log.read()
