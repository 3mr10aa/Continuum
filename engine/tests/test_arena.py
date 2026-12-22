"""The arena tab: identical inputs, timed outputs, blind review, blind judging, true authorship in
the record, one final table, and nothing executed before approval."""
import json, sys, tempfile, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from continuum_mcp.security import RunLog, PermissionGate, PermissionDenied
from continuum_mcp.orchestration import ModelSpec, Panel, Arena, PanelSizeError

def labels_in(prompt: str) -> list:
    return [line[4:].strip() for line in prompt.splitlines() if line.startswith("### ")]

class ReviewingCaller:
    """Answers like a provider: prose for the request, JSON for reviews and judging."""
    def __init__(self):
        self.seen = []
    def call(self, *, provider, base_url, model, messages, purpose="", keyless=False, max_tokens=None):
        self.seen.append({"model": model, "messages": messages, "purpose": purpose})
        prompt = messages[-1]["content"] if messages else ""
        if "Score every answer 0-10" in prompt:
            text = json.dumps({"reviews": [{"answer": l, "score": 7, "strengths": f"clear {l}", "weaknesses": f"short {l}"}
                                           for l in labels_in(prompt)]})
        elif "Score this answer 0-10" in prompt:
            text = json.dumps({"score": 6, "strengths": "solid", "weaknesses": "thin"})
        elif "Decide which one wins" in prompt:
            found = labels_in(prompt)
            text = json.dumps({"winner": found[0] if found else "Answer A", "reasons": "most complete",
                               "ranking": found})
        else:
            text = f"proposal {model.split('-')[-1]}: wall at level 2"
        return {"provider": provider, "model": model, "status": 200, "text": text,
                "usage": {"prompt_tokens": 5, "completion_tokens": 9, "total_tokens": 14}}

SPECS = [ModelSpec(n, "provider-delta", "http://example.invalid", f"m-{n}") for n in ("a", "b", "c", "d", "e")]

class ArenaTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.log = RunLog(root / "runlog")
        self.gate = PermissionGate(root / "grants.json", runlog=self.log)
        self.gate.grant("automation.model_call", user_words="automatic")
        self.caller = ReviewingCaller()
        self.panel = Panel(self.caller, self.log, root / "runs", self.gate)
        self.arena = Arena(self.panel)

    def tearDown(self): self.tmp.cleanup()

    def test_blinded_batched_is_eleven_calls_and_twenty_reviews(self):
        record = self.arena.run(SPECS, [{"role": "user", "content": "draw a wall"}], "wall")
        self.assertEqual(record["arena"]["calls"], 11)
        self.assertEqual(len(self.caller.seen), 11)
        reviews = record["arena"]["reviews"]
        self.assertEqual(len(reviews), 20, "5 reviewers x 4 others")
        self.assertTrue(all(r["blinded"] and r["mode"] == "batched" for r in reviews))
        self.assertTrue(all(r["strengths"] and r["weaknesses"] for r in reviews))
        self.assertEqual(record["status"], "awaiting_approval")
        self.assertIsNone(record["arena"]["executed"])

    def test_the_person_s_sentence_reaches_the_judge(self):
        """The defect he reported: one message sent in the arena never reached the judge.

        The run died before any call was made - `ArenaSettings(blinded=...)` on a class with
        no constructor - so the arena answered 500 and the sentence he typed reached nothing.
        The judge's own call is where the claim is checked: the person's message has to be in
        it, not only the answers it is judging.
        """
        asked = "ما هي عاصمة مصر؟"
        record = self.arena.run(SPECS[:2], [{"role": "user", "content": asked}], "capital")
        judge_calls = [c for c in self.caller.seen if c["purpose"].startswith("judge")]
        self.assertEqual(len(judge_calls), 1, "the judge is asked exactly once")
        contents = [m.get("content") or "" for m in judge_calls[0]["messages"]]
        self.assertTrue(any(asked in text for text in contents),
                        "the person's sentence is in the judge's messages")
        self.assertEqual(record["arena"]["judge"]["verdict"], "judged")

    def test_review_and_judge_prompts_carry_no_identity(self):
        record = self.arena.run(SPECS, [{"role": "user", "content": "draw a wall"}], "wall")
        run_id = record["run_id"]
        prompts = [s["messages"][-1]["content"] for s in self.caller.seen]
        for prompt in prompts[5:]:
            for secret in ("m-a", "m-b", "m-c", "m-d", "m-e", "provider-delta", run_id, "### a", "### b"):
                self.assertNotIn(secret, prompt, f"identity leaked into a review or judge prompt: {secret}")
        for prompt in prompts[5:]:
            self.assertIn("### Answer ", prompt)

    def test_labels_resolve_back_to_real_models(self):
        record = self.arena.run(SPECS, [{"role": "user", "content": "draw"}], "wall")
        maps = record["arena"]["label_maps"]
        self.assertEqual(len(maps["answers"]), 5)
        self.assertEqual(len(set(maps["answers"].values())), 5)
        by_reviewer = {m["reviewer"]: m["map"] for m in maps["reviews"]}
        checked = 0
        for row in record["arena"]["reviews"]:
            if row["label"] and row["target"]:
                self.assertEqual(by_reviewer[row["reviewer"]][row["label"]], row["target"])
                checked += 1
        self.assertEqual(checked, 20)
        self.assertIn(record["arena"]["judge"]["winner"], {s.name for s in SPECS})
        self.assertIn(record["arena"]["judge"]["winner_label"], maps["answers"])
        self.assertEqual(maps["answers"][record["arena"]["judge"]["winner_label"]],
                         record["arena"]["judge"]["winner"])
        logged = [r for r in self.log.read() if r.get("event") == "arena_labels"]
        self.assertEqual(len(logged), 1)
        self.assertEqual(logged[0]["answers"], maps["answers"])

    def test_table_shows_true_authorship_next_to_every_critique(self):
        record = self.arena.run(SPECS, [{"role": "user", "content": "draw"}], "wall")
        self.assertEqual(len(record["table"]), 5)
        for row in record["table"]:
            self.assertTrue(row["started_at"] and row["finished_at"])
            self.assertIsInstance(row["latency_ms"], int)
            self.assertEqual(row["reviews_received"], 4)
            self.assertEqual(row["review_average"], 7.0)
            reviewers = {c["reviewer"] for c in row["critiques"]}
            self.assertEqual(len(reviewers), 4)
            self.assertNotIn(row["model"], reviewers)
        self.assertIn("| model | start | finish |", record["table_markdown"])
        self.assertIn("awaiting your approval", record["table_markdown"])

    def test_pairwise_is_twenty_six_calls(self):
        record = self.arena.run(SPECS, [{"role": "user", "content": "draw"}], "wall", batched=False)
        self.assertEqual(record["arena"]["calls"], 26)
        self.assertEqual(len(self.caller.seen), 26)
        self.assertTrue(all(r["mode"] == "pairwise" for r in record["arena"]["reviews"]))
        self.assertEqual(len(record["arena"]["reviews"]), 20)

    def test_named_mode_shows_who_wrote_each_answer(self):
        record = self.arena.run(SPECS, [{"role": "user", "content": "draw"}], "wall", blinded=False)
        self.assertFalse(record["arena"]["settings"]["blinded"])
        prompts = [s["messages"][-1]["content"] for s in self.caller.seen[-11:] if "Score every answer" in s["messages"][-1]["content"]]
        self.assertTrue(any("### a" in p for p in prompts))

    def test_nothing_executes_until_approval_and_log_has_the_run(self):
        """Nothing runs until the button, and the button runs without the automation setting.

        The arena runs by default - his instruction - and its own approval runs with it, which
        `Panel.approve` records as a skipped scope rather than asking for a setting. The old
        expectation here (PermissionDenied until automation is on) was the rule from before
        that instruction and it failed against the code it was meant to guard.
        """
        record = self.arena.run(SPECS, [{"role": "user", "content": "draw"}], "wall")
        self.assertEqual(self.panel.get(record["run_id"])["status"], "awaiting_approval")
        self.assertIsNone(self.panel.get(record["run_id"])["arena"]["executed"])
        # The approval is the person's act, recorded once against the run (18 December): the
        # run record's own `arena` field is not authority any more.
        done = self.panel.approve_by_person(record["run_id"], surface="test")
        self.assertEqual(done["status"], "executed")
        self.assertEqual(done["arena"]["executed"]["model"], record["arena"]["judge"]["winner"])
        events = [r.get("event") for r in self.log.read()]
        self.assertIn("arena_complete", events)
        self.assertIn("run_approved", events)
        self.assertIn("permission_skipped", events)
        found = self.log.search(record["run_id"])
        self.assertTrue(found and found[-1]["event"] == "run_approved")

    def test_eight_models_run_and_the_judge_reads_eight_numbered_answers(self):
        """The panel Amr asked for on 2026-12-16: eight models, one request.

        Nothing here is a new rule - the review and judge steps already took a list - but the
        numbers are what a five-model assumption would have broken: eight answers, eight
        reviewers scoring seven others each, and a judge that sees the cards numbered 1 to 8.
        """
        eight = [ModelSpec(n, "provider-delta", "http://example.invalid", f"m-{n}") for n in "abcdefgh"]
        record = self.arena.run(eight, [{"role": "user", "content": "draw a wall"}], "wall")
        self.assertEqual(record["arena"]["calls"], 17, "8 answers + 8 reviews + 1 judge")
        self.assertEqual(len(record["arena"]["reviews"]), 56, "8 reviewers x 7 others")
        self.assertEqual(len(record["table"]), 8)
        self.assertTrue(all(row["reviews_received"] == 7 for row in record["table"]))
        numbers = sorted(record["arena"]["label_maps"]["answers"], key=lambda k: int(k.split()[-1]))
        self.assertEqual(numbers, [f"Answer {i}" for i in range(1, 9)])
        judge_prompt = [s["messages"][-1]["content"] for s in self.caller.seen if "Decide which one wins" in s["messages"][-1]["content"]][0]
        for i in range(1, 9):
            self.assertIn(f"### Answer {i}", judge_prompt)
        self.assertIn(record["arena"]["judge"]["winner"], {s.name for s in eight})
        self.assertEqual(record["status"], "awaiting_approval")

    def test_the_panel_is_two_to_eight_models_and_nothing_else(self):
        """His order was that the arena opens up to eight; one card is not a comparison."""
        def specs(n):
            return [ModelSpec(f"n{i}", "provider-delta", "http://example.invalid", f"m{i}") for i in range(n)]

        for count in (1, 9):
            with self.assertRaises(PanelSizeError) as caught:
                self.arena.run(specs(count), [{"role": "user", "content": "x"}], "wall")
            self.assertIn("between 2 and 8 models", str(caught.exception), f"{count} models must be refused")
        two = self.arena.run(specs(2), [{"role": "user", "content": "draw"}], "wall")
        self.assertEqual(len(two["table"]), 2)
        self.assertEqual(two["arena"]["calls"], 5, "2 answers + 2 reviews + 1 judge")
        self.assertEqual(len(two["arena"]["label_maps"]["answers"]), 2)

    def test_two_cards_with_the_same_model_each_get_a_reviewer_label(self):
        """Two cards can carry the same provider and model - the run on 2026-12-17 did.

        Keyed by provider/model, the second card overwrote the first: seven labels for eight
        reviewers, and every critique written by the survivor was attributed to it. The card's
        position in the panel is the identity that cannot collide.
        """
        twin = [ModelSpec("same-a", "provider-delta", "http://example.invalid", "m-same"),
                ModelSpec("same-b", "provider-delta", "http://example.invalid", "m-same")]
        record = self.arena.run(twin, [{"role": "user", "content": "draw"}], "wall")
        labels = record["arena"]["label_maps"]["reviewers"]
        self.assertEqual(len(labels), 2, "one label per card, not one per provider/model")
        self.assertEqual(len(set(labels.values())), 2, "two reviewers must not share a label")
        self.assertEqual(record["arena"]["calls"], 5, "2 answers + 2 reviews + 1 judge")
        self.assertEqual(len(record["arena"]["reviews"]), 2, "each card reviews the other")
        self.assertEqual({r["reviewer_card"] for r in record["arena"]["reviews"]}, {1, 2})
        self.assertEqual({r["target_card"] for r in record["arena"]["reviews"]}, {1, 2})
        # Each card keeps its own score, even though both rows carry the same model name.
        self.assertEqual([row["reviews_received"] for row in record["table"]], [1, 1])

    def test_identical_inputs_to_every_model(self):
        record = self.arena.run(SPECS, [{"role": "user", "content": "draw"}], "wall")
        self.assertEqual(len({r["messages_hash"] for r in record["results"]}), 1)
        raw = [s["messages"] for s in self.caller.seen[:5]]
        self.assertEqual(len({json.dumps(m, sort_keys=True) for m in raw}), 1)

if __name__ == "__main__":
    unittest.main()


class RunIdTests(unittest.TestCase):
    """Two runs in the same second with the same input must not share a file."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.log = RunLog(root / "runlog")
        self.gate = PermissionGate(root / "grants.json", runlog=self.log)
        self.gate.grant("automation.model_call", user_words="automatic")
        self.panel = Panel(ReviewingCaller(), self.log, root / "runs", self.gate)
        self.runs = root / "runs"

    def tearDown(self): self.tmp.cleanup()

    def test_the_same_input_twice_in_one_second_keeps_both_files(self):
        messages = [{"role": "user", "content": "draw the same wall"}]
        one = self.panel.run(SPECS[:1], messages, "wall")
        two = self.panel.run(SPECS[:1], messages, "wall")
        self.assertNotEqual(one["run_id"], two["run_id"])
        self.assertTrue((self.runs / f"{one['run_id']}.json").exists())
        self.assertTrue((self.runs / f"{two['run_id']}.json").exists())
        self.assertEqual(one["input_hash"], two["input_hash"], "the input really is identical")


class JudgeContractTests(unittest.TestCase):
    """The judge's JSON is enforced, not hoped for.

    A reasoning model answered the verdict prompt in prose and the old code fell back to the
    review average and stored that as the verdict. A retry with the schema restated fixes the
    common case; a judge that still will not comply is a stated judge failure, not a winner.
    """

    class ProseFirstCaller(ReviewingCaller):
        """Prose the first time it is asked for a verdict, JSON when the schema is restated."""
        def __init__(self):
            super().__init__()
            self.verdict_asks = 0

        def call(self, *, provider, base_url, model, messages, purpose="", keyless=False, max_tokens=None):
            joined = " ".join(str(m.get("content") or "") for m in messages)
            if "Decide which one wins" in joined:
                self.verdict_asks += 1
                self.seen.append({"model": model, "messages": messages, "purpose": purpose})
                if "not the JSON object" in joined:
                    labels = [line[4:].strip() for line in joined.splitlines() if line.startswith("### ")]
                    return {"provider": provider, "model": model, "status": 200,
                            "text": json.dumps({"winner": labels[0], "reasons": "asked again",
                                                "ranking": labels}), "usage": {}}
                return {"provider": provider, "model": model, "status": 200,
                        "text": "Answer 1 looks best to me. It is clearer.", "usage": {}}
            return ReviewingCaller.call(self, provider=provider, base_url=base_url, model=model,
                                        messages=messages, purpose=purpose, keyless=keyless)

    class ProseOnlyCaller(ProseFirstCaller):
        """Never complies, however the schema is restated."""
        def call(self, *, provider, base_url, model, messages, purpose="", keyless=False, max_tokens=None):
            joined = " ".join(str(m.get("content") or "") for m in messages)
            if "Decide which one wins" in joined:
                self.verdict_asks += 1
                self.seen.append({"model": model, "messages": messages, "purpose": purpose})
                return {"provider": provider, "model": model, "status": 200,
                        "text": "I would rather explain in prose which answer I prefer.", "usage": {}}
            return ReviewingCaller.call(self, provider=provider, base_url=base_url, model=model,
                                        messages=messages, purpose=purpose, keyless=keyless)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.log = RunLog(root / "runlog")
        self.gate = PermissionGate(root / "grants.json", runlog=self.log)
        self.gate.grant("automation.model_call", user_words="automatic")
        self.root = root

    def tearDown(self): self.tmp.cleanup()

    def _arena(self, caller):
        panel = Panel(caller, self.log, self.root / "runs", self.gate)
        return Arena(panel), panel

    def test_a_prose_verdict_is_asked_again_and_then_judged(self):
        caller = self.ProseFirstCaller()
        arena, _ = self._arena(caller)
        record = arena.run(SPECS, [{"role": "user", "content": "draw"}], "wall")
        judge = record["arena"]["judge"]
        self.assertEqual(judge["verdict"], "judged")
        self.assertEqual(judge["attempts"], 2)
        self.assertTrue(judge["winner"])
        self.assertEqual(record["arena"]["calls"], 12, "5 answers + 5 reviews + 2 judge attempts")
        self.assertEqual(caller.verdict_asks, 2)

    def test_a_judge_that_never_complies_is_a_stated_failure_not_a_winner(self):
        caller = self.ProseOnlyCaller()
        arena, panel = self._arena(caller)
        record = arena.run(SPECS, [{"role": "user", "content": "draw"}], "wall")
        judge = record["arena"]["judge"]
        self.assertEqual(judge["verdict"], "judge_failed")
        self.assertIsNone(judge["winner"])
        self.assertIsNone(judge["winner_label"])
        self.assertIn("no verdict", judge["reasons"])
        self.assertIsNone(record["decision"])
        self.assertIn("No verdict", record["table_markdown"])
        self.assertNotIn("Winner:", record["table_markdown"])
        # The review average is still a column and the leader is still named - as a ranking,
        # not as the decision.
        self.assertIn(record["arena"]["strongest"], {s.name for s in SPECS})
        self.gate.set_automation(automatic=True, surface="settings")
        with self.assertRaises(RuntimeError) as caught:
            panel.approve_by_person(record["run_id"], surface="test")
        self.assertIn("no verdict to approve", str(caught.exception))
        completed = [r for r in self.log.read() if r.get("event") == "arena_complete"]
        self.assertEqual(completed[-1]["verdict"], "judge_failed")


class EmptyAnswerTests(unittest.TestCase):
    """A run where nothing came back must not be filed as done."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.log = RunLog(root / "runlog")
        self.gate = PermissionGate(root / "grants.json", runlog=self.log)
        self.gate.grant("automation.model_call", user_words="automatic")
        self.runs = root / "runs"

    def tearDown(self): self.tmp.cleanup()

    class _Empty:
        def call(self, **kw):
            return {"provider": kw["provider"], "model": kw["model"], "status": 200, "text": "",
                    "usage": {"prompt_tokens": 1, "completion_tokens": 0, "total_tokens": 1}}

    class _Silent(_Empty):
        def call(self, **kw):
            return {"provider": kw["provider"], "model": kw["model"], "status": 200, "text": "ok",
                    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}

    def test_nothing_answered_is_not_complete(self):
        panel = Panel(self._Empty(), self.log, self.runs, self.gate)
        record = panel.run(SPECS[:2], [{"role": "user", "content": "x"}], "wall")
        self.assertEqual(record["status"], "empty")
        self.assertEqual(json.loads((self.runs / f"{record['run_id']}.json").read_text())["status"], "empty")

    def test_one_of_two_answered_is_partial(self):
        class Half(EmptyAnswerTests._Empty):
            def __init__(self): self.n = 0
            def call(self, **kw):
                self.n += 1
                text = "answer" if self.n == 1 else ""
                return {"provider": kw["provider"], "model": kw["model"], "status": 200, "text": text,
                        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}
        panel = Panel(Half(), self.log, self.runs, self.gate)
        record = panel.run(SPECS[:2], [{"role": "user", "content": "x"}], "wall")
        self.assertEqual(record["status"], "partial")

    def test_all_answered_is_still_complete(self):
        panel = Panel(self._Silent(), self.log, self.runs, self.gate)
        record = panel.run(SPECS[:2], [{"role": "user", "content": "x"}], "wall")
        self.assertEqual(record["status"], "complete")


class RedactionOnDiskTests(unittest.TestCase):
    """A key said in the chat must not be in the run file on disk."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.log = RunLog(root / "runlog")
        self.gate = PermissionGate(root / "grants.json", runlog=self.log)
        self.gate.grant("automation.model_call", user_words="automatic")
        self.runs = root / "runs"

    def tearDown(self): self.tmp.cleanup()

    def test_a_key_in_the_message_is_not_written_to_the_run_file(self):
        class Echo:
            def call(self, **kw):
                said = kw["messages"][-1]["content"]
                return {"provider": kw["provider"], "model": kw["model"], "status": 200,
                        "text": f"you said {said}", "usage": {"total_tokens": 3}}
        panel = Panel(Echo(), self.log, self.runs, self.gate)
        secret = "sk-test-abcdefghijklmnop1234567890"
        record = panel.run(SPECS[:1], [{"role": "user", "content": f"my key is {secret} draw a wall"}], "wall")
        # The caller still gets what was said, so the screen is unchanged.
        self.assertIn(secret, record["messages"][0]["content"])
        # Nothing under the runs directory holds it.
        hits = 0
        for path in self.runs.rglob("*"):
            if path.is_file():
                hits += path.read_text(encoding="utf-8", errors="replace").count(secret)
        self.assertEqual(hits, 0, "the key reached a file under runs/")
        self.assertEqual(len(list(self.runs.glob("*.json"))), 1, "one record was written")
