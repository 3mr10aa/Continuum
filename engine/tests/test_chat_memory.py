"""The local memory: one record per turn, and the block the next model reads.

The defect these tests hold shut: the collector wrote every reply without the question beside
it and nothing ever read it back, so a model began every turn with no knowledge of the turn
before it and did the same work again.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp import memory  # noqa: E402
from continuum_mcp.collector import Collector  # noqa: E402


def _collector(tmp_path):
    return Collector(tmp_path / "collector")


def test_a_turn_is_written_with_its_question_beside_its_answer(tmp_path):
    collector = _collector(tmp_path)
    memory.write(collector,
                 memory.turn_record(question="ارسم الدور التاني", answer="تم، ٤٨ عنصر",
                                    model="gpt-4o", provider="openai", session_id="conv-1",
                                    tools=["dwg.inspect", "model.build"], files=["plan.dxf"]),
                 session_id="conv-1")
    rows = collector.read()
    turns = [r for r in rows if r.get("kind") == "turn"]
    assert len(turns) == 1
    assert turns[0]["question"] == "ارسم الدور التاني"
    assert turns[0]["answer"] == "تم، ٤٨ عنصر"
    assert turns[0]["session_id"] == "conv-1"
    assert turns[0]["tools"] == ["dwg.inspect", "model.build"]


def test_the_next_turn_reads_the_one_before_it(tmp_path):
    collector = _collector(tmp_path)
    for i, question in enumerate(["ارسم الدور التاني", "كمّل", "اعمل جدول كميات"], start=1):
        memory.write(collector,
                     memory.turn_record(question=question, answer=f"answer {i}", model="m",
                                        session_id="conv-1"),
                     session_id="conv-1")
    turns = memory.recent(collector, session_id="conv-1")
    assert [t["question"] for t in turns["same"]] == ["ارسم الدور التاني", "كمّل", "اعمل جدول كميات"]
    block = memory.render(turns)
    assert "This conversation so far, oldest first:" in block
    assert block.index("ارسم الدور التاني") < block.index("اعمل جدول كميات")


def test_another_conversation_is_remembered_but_kept_apart(tmp_path):
    collector = _collector(tmp_path)
    memory.write(collector, memory.turn_record(question="سؤال قديم", answer="a", session_id="old"),
                 session_id="old")
    memory.write(collector, memory.turn_record(question="سؤال هنا", answer="b", session_id="new"),
                 session_id="new")
    turns = memory.recent(collector, session_id="new")
    assert [t["question"] for t in turns["same"]] == ["سؤال هنا"]
    assert [t["question"] for t in turns["other"]] == ["سؤال قديم"]
    block = memory.render(turns)
    assert "Earlier conversations on this machine" in block


def test_a_reply_without_a_turn_is_not_invented_into_memory(tmp_path):
    collector = _collector(tmp_path)
    collector.record_reply(session_id="conv-1", provider="p", model="m", text="an answer")
    assert memory.recent(collector, session_id="conv-1") == {"same": [], "other": []}
    assert memory.render({"same": [], "other": []}) == ""


def test_the_block_is_bounded_and_keeps_the_newest(tmp_path):
    collector = _collector(tmp_path)
    for i in range(12):
        memory.write(collector,
                     memory.turn_record(question=f"q{i}", answer="x" * 800, session_id="c"),
                     session_id="c")
    block = memory.render(memory.recent(collector, session_id="c", limit=12), max_chars=900)
    assert len(block) <= 905
    assert "q11" in block, "the newest turn was cut instead of the oldest"


def test_the_question_is_the_persons_last_words_whatever_the_shape(tmp_path):
    assert memory.question_of([{"role": "user", "content": "أول"},
                               {"role": "assistant", "content": "رد"},
                               {"role": "user", "content": "  تاني  "}]) == "تاني"
    assert memory.question_of([{"role": "user",
                                "content": [{"type": "text", "text": "من صورة"}]}]) == "من صورة"
    assert memory.question_of([]) == ""


def test_a_turn_that_failed_is_remembered_as_a_failure(tmp_path):
    collector = _collector(tmp_path)
    memory.write(collector, memory.turn_record(question="q", answer="", model="m",
                                               status="failed", session_id="c"), session_id="c")
    block = memory.render(memory.recent(collector, session_id="c"))
    assert "nothing — the turn failed (failed)" in block


def test_the_record_is_redacted_by_the_collector_it_is_written_through(tmp_path):
    collector = _collector(tmp_path)
    memory.write(collector,
                 memory.turn_record(question="المفتاح gsk_abcdefghijklmnopqrstuvwxyz0123456789",
                                    answer="a", session_id="c"), session_id="c")
    raw = "".join(p.read_text(encoding="utf-8") for p in (tmp_path / "collector").glob("*.jsonl"))
    assert "gsk_abcdefghijklmnopqrstuvwxyz0123456789" not in raw
    assert json.loads(raw.splitlines()[0])["kind"] == "turn"


def test_an_arena_round_is_remembered_in_the_same_log(tmp_path):
    collector = _collector(tmp_path)
    memory.write(collector, memory.turn_record(
        question="أي إجابة أحسن؟", answer="arena: 4 model(s) answered; the judge named P2/b - أوضح",
        model="P2/b", status="arena", source="arena"), session_id="c")
    block = memory.render(memory.recent(collector, session_id=""))
    assert "[arena]" in block
    assert "the judge named P2/b" in block


def test_a_round_of_the_arena_is_remembered_by_the_route(tmp_path):
    """ج٣: a round goes into the same log, with the question and the judge's verdict."""
    from continuum_mcp.http_api import _remember_run
    collector = _collector(tmp_path)

    class App:
        run_log = type("Log", (), {"append": staticmethod(lambda row: None)})()

    app = App()
    app.collector = collector
    record = {"results": [{}, {}, {}, {}],
              "arena": {"judge": {"winner": "P2/b", "reasons": "أوضح إجابة"}}}
    _remember_run(app, record, [{"role": "user", "content": "أي إجابة أحسن؟"}], session_id="c")
    turns = [r for r in collector.read() if r.get("kind") == "turn"]
    assert len(turns) == 1
    assert turns[0]["source"] == "arena"
    assert turns[0]["question"] == "أي إجابة أحسن؟"
    assert "P2/b" in turns[0]["answer"] and "أوضح إجابة" in turns[0]["answer"]
    assert "4 model(s)" in turns[0]["answer"]


def test_the_block_is_a_ledger_and_not_the_earlier_reply(tmp_path):
    """The earlier answer's words are the transcript's job, not the memory block's."""
    collector = _collector(tmp_path)
    memory.write(collector, memory.turn_record(
        question="كام عنصر في example_r13.dwg؟",
        answer="example_r13.dwg فيه 1484 عنصر", model="m", session_id="c",
        tools=["dwg.inspect"], files=["example_r13.dwg"]), session_id="c")
    turns = memory.recent(collector, session_id="c")
    assert "1484" in memory.render(turns), "the prose is there when it is asked for"
    ledger = memory.render(turns, answers=False)
    assert "1484" not in ledger, "the earlier reply's words were handed to the next turn again"
    assert "example_r13.dwg" in ledger, "what the turn touched is part of the record"
    assert "dwg.inspect" in ledger, "which tool ran is part of the record"
    assert "he asked:" in ledger
