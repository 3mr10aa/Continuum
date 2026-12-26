"""The keyless chain ending must not end the turn while the local model is here.

Measured on the CI build of 26 December: the same install answered 6 characters from
`qwen3-1.7b-q4_k_m` in one step, and a chat message died with `keyless_none` - "no provider
without a key answered" - in another. The chain had one more model on disk that it never asked.
"""
from types import SimpleNamespace

from continuum_mcp.http_api import local_can_answer


def _app(model_id="qwen3-1.7b-q4_k_m", ready=True, present=True):
    if not present:
        return SimpleNamespace(local_runtime=None)
    return SimpleNamespace(local_runtime=SimpleNamespace(model_id=model_id,
                                                        artifacts_ready=lambda: ready))


def test_a_ready_local_model_nobody_asked_can_answer():
    assert local_can_answer(_app(), set()) is True


def test_the_same_model_is_not_asked_twice_in_one_turn():
    assert local_can_answer(_app(), {"qwen3-1.7b-q4_k_m"}) is False


def test_a_model_that_is_not_ready_yet_cannot_answer():
    # Loading is not answering; the keyless branch already has its own sentence for that.
    assert local_can_answer(_app(ready=False), set()) is False


def test_a_machine_with_no_local_runtime_cannot_answer():
    assert local_can_answer(_app(present=False), set()) is False


def test_a_runtime_that_cannot_say_whether_it_is_ready_is_not_ready():
    app = SimpleNamespace(local_runtime=SimpleNamespace(
        model_id="qwen3-1.7b-q4_k_m",
        artifacts_ready=lambda: (_ for _ in ()).throw(RuntimeError("no disk"))))
    assert local_can_answer(app, set()) is False
