"""The engine counts a request before it sends it.

On 26 December the local server refused a 5047-token request with "request (5047 tokens) exceeds
the available context size (2048 tokens)", and that refusal reached the person as "no provider
without a key answered". The count has to happen here, and what it shortens has to be said.
"""
from types import SimpleNamespace

from continuum_mcp.http_api import context_budget, fit_to_context, estimate_tokens

LOCAL = "continuum-local"


def _app(context=2048):
    return SimpleNamespace(local_runtime=SimpleNamespace(context=context))


def _events():
    """Collect the stream events the way the wire names them: `emit("log", {"event": ...})`
    arrives as the event it names, not as "log"."""
    seen = []
    return seen, (lambda name, payload: seen.append((payload.get("event") or name, payload)))


def _surface(specs=40):
    return SimpleNamespace(specs=[{"type": "function", "function": {"name": f"t{i}"}} for i in range(specs)])


def test_a_small_request_fits_and_nothing_is_taken_away():
    seen, emit = _events()
    messages = [{"role": "user", "content": "hello"}]
    surface = _surface(2)
    out_messages, out_surface = fit_to_context(_app(8192), {"provider": LOCAL}, messages, surface, emit)
    assert out_messages is messages and out_surface is surface
    assert [name for name, _ in seen] == ["context_budget"]
    assert seen[0][1]["fits"] is True and seen[0][1]["limit"] == 8192


def test_a_request_too_large_for_the_context_is_shortened_and_said_so():
    seen, emit = _events()
    messages = [{"role": "system", "content": "x" * 40_000},
                {"role": "user", "content": "y" * 20_000}]
    out_messages, out_surface = fit_to_context(_app(2048), {"provider": LOCAL}, messages, _surface(40), emit)
    names = [name for name, _ in seen]
    assert "prompt_shortened" in names, names
    assert "tools_dropped" in names, names
    assert out_surface is None, "the tool list stayed after the request was too large"
    assert len(out_messages[0]["content"]) < 40_000
    # The read itself is never silently cut: the message that carried it is untouched.
    assert out_messages[1]["content"] == "y" * 20_000


def test_a_request_that_still_does_not_fit_says_so_and_is_not_cut():
    seen, emit = _events()
    messages = [{"role": "user", "content": "y" * 60_000}]
    out_messages, out_surface = fit_to_context(_app(2048), {"provider": LOCAL}, messages, _surface(2), emit)
    names = [name for name, _ in seen]
    assert "context_over" in names, names
    assert out_messages[0]["content"] == "y" * 60_000


def test_a_hosted_model_has_no_local_limit_to_count_against():
    budget = context_budget(_app(2048), {"provider": "openai"}, [{"role": "user", "content": "x" * 100_000}], None)
    assert budget["limit"] == 0 and budget["fits"] is True


def test_the_estimate_grows_with_what_is_sent():
    small = estimate_tokens([{"role": "user", "content": "hi"}], [])
    large = estimate_tokens([{"role": "user", "content": "hi" * 5000}], _surface(10).specs)
    assert large > small * 10
