"""The instructions a chat model is handed: who it is, what it can do, how it opens.

The defect these tests hold shut: the chat route sent the formatting contract and nothing else,
so a model answered a greeting with "I am a cloud model, how can I help you inside Continuum" -
a true description of the one line it had been given.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp import instructions as ci  # noqa: E402
from continuum_mcp.instructions import FORMATTING_CONTRACT, GROUPS  # noqa: E402

TOOLS = ["ping", "discover"]


def block(**kwargs) -> str:
    return ci.chat_instructions(TOOLS, **kwargs)


def test_the_model_is_told_what_it_is_and_that_it_is_not_a_cloud_model():
    text = block()
    assert "CONTINUUM" in text
    assert "Never describe yourself as a cloud model" in text
    assert "You work inside this application" in text


def test_the_model_is_told_not_to_write_the_opening():
    """The program prints his line itself; a model that writes it too would say it twice."""
    text = block()
    assert "That line is not yours to write" in text
    assert "Never greet, never introduce yourself" in text
    assert ci.OPENING_EXAMPLE not in text, "the model was handed the line to paste"
    assert "it is the task he chose" in text


def test_his_own_wording_is_kept_for_the_program_that_prints_it():
    # 21:52 EET 21 December, Telegram 210801749.
    assert ci.OPENING_EXAMPLE.startswith("أهلاً أنا كونتينيوم")
    assert ci.OPENING_EXAMPLE.endswith("تحب نبدأ بإيه؟")


def test_the_capabilities_are_the_registry_groups_of_the_tools_offered():
    text = ci.chat_instructions(["ping", "dwg.inspect", "knowledge.list"])
    for name in ("drawing", "knowledge", "system"):
        assert f"- {name}: {GROUPS[name]}" in text
    assert "- keys:" not in text, "a group no offered tool belongs to was still listed"


def test_the_memory_rule_arrives_only_with_memory_and_carries_it():
    assert "The block below is what earlier turns" not in block()
    with_memory = block(memory="[1] 21:04 — he asked: ارسم الدور التاني")
    assert "The block below is what earlier turns" in with_memory
    assert "ارسم الدور التاني" in with_memory


def test_the_turn_leaves_a_record_for_the_next_model():
    text = block()
    assert "the next model in this conversation reads it" in text
    assert "must not redo" in text


def test_the_local_model_gets_one_arabic_line_and_not_the_english_contract():
    text = ci.chat_instructions(TOOLS, local=True)
    assert "كونتينيوم" in text
    assert FORMATTING_CONTRACT not in text
    assert len(text) < 300, "the local model was handed a block a 0.6B cannot hold"


def test_the_formatting_contract_is_still_inside_the_block():
    assert FORMATTING_CONTRACT in block()
