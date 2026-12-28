"""What a provider states about a model's inputs, and what silence means.

The chat used to send a picture to every model it was given, including one the provider says
takes no images: the model answered without it and nothing said the picture had been wasted.
The listing now carries the provider's own statement, and `None` is the provider saying nothing
- which is not the same as saying no.
"""
from __future__ import annotations

from continuum_mcp.model_listing import normalise, vision_of


def test_a_model_that_states_image_input_says_so():
    assert vision_of({"architecture": {"input_modalities": ["text", "image"]}}) is True


def test_a_model_that_states_text_only_says_no():
    assert vision_of({"architecture": {"input_modalities": ["text"]}}) is False


def test_a_provider_that_states_nothing_is_unknown_not_a_no():
    assert vision_of({}) is None
    assert vision_of({"architecture": {}}) is None
    assert vision_of({"architecture": {"input_modalities": []}}) is None


def test_the_listing_carries_it_per_model():
    payload = {"data": [
        {"id": "vendor/eyes", "architecture": {"input_modalities": ["text", "image"]}},
        {"id": "vendor/blind", "architecture": {"input_modalities": ["text"]}},
        {"id": "vendor/silent"},
    ]}
    rows = {row["id"]: row for row in normalise(payload, "openrouter")}
    assert rows["vendor/eyes"]["vision"] is True
    assert rows["vendor/blind"]["vision"] is False
    assert rows["vendor/silent"]["vision"] is None
