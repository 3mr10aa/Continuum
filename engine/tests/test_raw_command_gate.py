"""A raw command is guided, not forbidden.

The person's rule, in his own words: the ability for the model to write raw commands is a great
thing and he does not want to lose it - but the power is guided, with a question about the thing
before doing it, and the raw command runs against a backup.

So this gate is narrow on purpose. It is about raw commands only: text the model wrote, handed to
a program that will do what it says. A tool call with defined inputs is not this, and it must not
start asking, because the standing rule is that small technical decisions are taken and reported
after.
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from continuum_mcp.programs.autodesk import gate  # noqa: E402


class RawQuestionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.dir = Path(self.temp.name)

    def test_the_question_shows_the_command_itself_not_a_summary(self):
        command = '_.-INSERT "block name" 0,0 1 1 0'
        questions = gate.raw_questions("local_command", {"command": command})
        self.assertEqual(questions[0]["id"], "command")
        self.assertIn(command, questions[0]["question"],
                      "the person is asked to approve a command they cannot see")

    def test_the_question_names_where_it_runs_and_the_paths_it_touches(self):
        drawing = self.dir / "plan.dwg"
        drawing.write_bytes(b"dwg")
        questions = gate.raw_questions("local_command", {"command": f'_.OPEN "{drawing}"'})
        self.assertEqual(questions[1]["id"], "where")
        self.assertIn(str(drawing), questions[1]["question"])

    def test_a_destructive_command_gets_a_second_separate_question(self):
        questions = gate.raw_questions("local_command", {"command": "DEL /s C:\\work\\*"})
        self.assertEqual([q["id"] for q in questions], ["command", "where", "destructive"],
                         "a destructive class was confirmed once instead of twice")

    def test_an_ordinary_command_gets_no_second_confirmation(self):
        questions = gate.raw_questions("local_command", {"command": "_.ZOOM E"})
        self.assertEqual([q["id"] for q in questions], ["command", "where"],
                         "every command is being treated as destructive")

    def test_the_destructive_classes_are_the_ones_that_destroy(self):
        for command in ("format D:", "diskpart", "rm -rf /", "rmdir /s C:\\x",
                        "dd if=/dev/zero of=/dev/sda", "_.ERASE ALL"):
            self.assertTrue(gate.destructive_reasons(command), command)
        for command in ("_.ZOOM E", "_.SAVEAS out.dwg", "_.-INSERT block 0,0"):
            self.assertFalse(gate.destructive_reasons(command), command)

    def test_a_tool_with_defined_inputs_is_not_gated_as_a_raw_command(self):
        """`local_open` takes a path, not a command. It keeps the ordinary question."""
        self.assertNotIn("local_open", gate.RAW_COMMAND_TOOLS)
        self.assertNotIn("local_saveas", gate.RAW_COMMAND_TOOLS)
        self.assertEqual(set(gate.RAW_COMMAND_TOOLS), {"local_command", "autocad_run_script"})


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.dir = Path(self.temp.name)

    def test_a_file_the_command_names_is_copied_before_it_runs(self):
        drawing = self.dir / "plan.dwg"
        drawing.write_bytes(b"the original")
        made = gate.make_backups(f'_.OPEN "{drawing}"', "20261218T230000")
        self.assertEqual(len(made), 1)
        backup = Path(made[0]["backup"])
        self.assertTrue(backup.exists(), "the backup was not written")
        self.assertEqual(backup.read_bytes(), b"the original")
        self.assertIn(str(backup), made[0]["restored_by"])
        self.assertIn(str(drawing), made[0]["restored_by"])

    def test_a_path_that_is_not_a_file_is_not_pretended_to_be_backed_up(self):
        made = gate.make_backups(f'_.OPEN "{self.dir / "missing.dwg"}"', "20261218T230000")
        self.assertEqual(made, [])

    def test_the_question_says_what_will_be_copied(self):
        drawing = self.dir / "plan.dwg"
        drawing.write_bytes(b"dwg")
        questions = gate.raw_questions("local_command", {"command": f'_.OPEN "{drawing}"'})
        self.assertIn(str(drawing), questions[1]["question"])
        self.assertIn("copied", questions[1]["question"])

    def test_the_question_says_when_nothing_can_be_copied(self):
        questions = gate.raw_questions("local_command", {"command": "_.ZOOM E"})
        self.assertIn("no backup", questions[1]["question"],
                      "a command with no backupable file was approved as if it had one")


if __name__ == "__main__":       # pragma: no cover
    unittest.main()
