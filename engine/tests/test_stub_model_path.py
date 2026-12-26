"""The stub must read the file out of the message that asks for it.

It lives in the engine's suite because that is the suite CI runs; the stub it exercises is
.github/scripts/stub_model.py, loaded by path. Measured on the run of 26 December: a proof that
asked about example_r14.dwg was answered about example_r13.dwg, because the stub took the first
path it found and the engine's system prompt is the first message.
"""
import importlib.util
import pathlib

STUB = pathlib.Path(__file__).resolve().parents[2] / ".github" / "scripts" / "stub_model.py"
_spec = importlib.util.spec_from_file_location("stub_model_under_test", STUB)
stub = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(stub)

R13 = r"D:\a\_temp\chain-drawings\example_r13.dwg"
R14 = r"D:\a\_temp\chain-drawings\example_r14.dwg"


def test_the_persons_message_wins_over_the_system_prompt():
    path, role = stub.named_path([
        {"role": "system", "content": f"the drawing open is {R13}"},
        {"role": "user", "content": f"open {R14} and tell me what is in it"},
    ])
    assert (path, role) == (R14, "user")


def test_the_last_message_that_names_a_file_is_the_one_asked_about():
    path, role = stub.named_path([
        {"role": "user", "content": f"open {R13} and tell me what is in it"},
        {"role": "assistant", "content": "read it"},
        {"role": "user", "content": f"and now {R14}"},
    ])
    assert (path, role) == (R14, "user")


def test_a_last_message_with_no_path_falls_back_to_the_one_before_it():
    path, role = stub.named_path([
        {"role": "user", "content": f"open {R14} and tell me what is in it"},
        {"role": "assistant", "content": "read it"},
        {"role": "user", "content": "and how many walls are in it?"},
    ])
    assert (path, role) == (R14, "user")


def test_nothing_anywhere_is_an_empty_answer_not_a_guess():
    assert stub.named_path([{"role": "user", "content": "hello"}]) == ("", "")
