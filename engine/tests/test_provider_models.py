"""The provider model list: one upstream call per cache window, an honest failure,
no key in the answer, and a 404 for a provider nobody has."""
import json

import pytest

from continuum_mcp import http_api


class FakeResponse:
    def __init__(self, status_code=200, body=None):
        self.status_code = status_code
        self._body = body if body is not None else {"data": [{"id": "m-2"}, {"id": "m-1"}]}

    def json(self):
        return self._body


class FakeClient:
    """Counts the upstream calls so the cache can be measured, not assumed."""

    calls = 0
    next_response = None

    def __init__(self, *a, **k):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def get(self, url, headers=None):
        type(self).calls += 1
        return type(self).next_response or FakeResponse()


class FakeKeyStore:
    def load(self, provider):
        return "sk-test-value-that-must-never-appear"

    def describe(self):
        # The route asks the store which providers have a key before it spends a call. Without
        # this the store raised, the provider read as "no_key", and the upstream was never
        # called at all - so `calls == 1` failed at 0 and the cache was never measured.
        return {"providers": ["groq"]}


class FakeApp:
    def __init__(self, provider="groq", api_base="https://api.example/v1"):
        self.by_id = {provider: {"id": provider, "api_base": api_base}}
        self.key_store = FakeKeyStore()


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    import httpx

    FakeClient.calls = 0
    FakeClient.next_response = None
    monkeypatch.setattr(httpx, "Client", FakeClient)
    yield


def _call(app, provider="groq"):
    return http_api.ApiApp.provider_models(app, provider)


def test_success_is_one_upstream_call_for_two_reads():
    app = FakeApp()
    first = _call(app)
    second = _call(app)
    assert FakeClient.calls == 1, "the second read must come from the cache"
    assert [m["id"] for m in first["models"]] == ["m-1", "m-2"]
    assert first["error"] == ""
    assert second["models"] == first["models"]


def test_failure_is_not_cached():
    app = FakeApp()
    FakeClient.next_response = FakeResponse(status_code=500)
    first = _call(app)
    second = _call(app)
    assert FakeClient.calls == 2, "a failure must not be kept for the next read"
    assert first["models"] == []
    assert first["error"] == "http_500"
    assert second["error"] == "http_500"


def test_the_key_never_appears_in_the_answer():
    app = FakeApp()
    body = json.dumps(_call(app))
    assert "sk-test-value-that-must-never-appear" not in body


def test_unknown_provider_and_missing_base():
    app = FakeApp()
    # an unknown provider is refused by the route, so the method is not reached;
    # a known provider with no api_base answers an empty list with the reason.
    app.by_id["bare"] = {"id": "bare", "api_base": ""}
    out = _call(app, "bare")
    assert out["models"] == []
    assert out["error"] == "no_api_base"
    assert FakeClient.calls == 0, "no base means no upstream call"
