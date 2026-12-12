"""The arena tab, as Amr described it.

Five models on one request with byte-identical input; every model's raw output stored with its
exact start and finish time and latency; then each model reviews the others; then the strongest
model judges the collected replies and says which wins and why.

Anonymity is the rule: what travels to a model is the answer text only - no model name, no
provider, no timestamp, no run id, and the answers are shuffled so position carries no identity.
The label -> real model mapping lives here, is written to the local run log, and is never sent to
a model. The judge is blind too: it answers in labels, and this module resolves them back before
anything is stored or shown. The stored record and the table carry true authorship next to every
score and critique.

Nothing executes until the user approves.
"""
from __future__ import annotations
import json, random
from dataclasses import dataclass

LABELS = "ABCDEFGH"


@dataclass
class ArenaSettings:
    blinded: bool = True      # a reviewer or judge never learns which model wrote an answer
    batched: bool = True      # one review call per model scoring all the others at once


def _normalise(label: str, labels: dict) -> str | None:
    """Models answer 'A', 'Answer A' or the full label; all three resolve to the same key."""
    label = str(label or "").strip()
    if label in labels:
        return label
    for candidate in (f"Answer {label}", label.replace("Answer ", ""), label.upper()):
        if candidate in labels:
            return candidate
    return None


class Arena:
    """Owns the review and judge steps; Panel owns the raw run, the run file and the permission gate."""

    def __init__(self, panel, rng=None):
        self.panel = panel
        self.rng = rng or random.SystemRandom()

    # ---- prompts carry text, never identity ------------------------------
    @staticmethod
    def _names_in_play(specs: list) -> list:
        """Every spelling of a model's identity this run could leak: the key, the id, the family."""
        names = set()
        for spec in specs:
            for value in (getattr(spec, "name", ""), getattr(spec, "model", "")):
                value = str(value or "").strip()
                if len(value) < 4:
                    # A one- or two-letter name is a word in ordinary prose ("a", "b", "ai"), and
                    # scrubbing it would shred the answers instead of blinding them.
                    continue
                names.add(value)
                names.add(value.split("/")[-1])
                family = value.split("/")[-1].split("-")[0]
                if len(family) >= 4:
                    names.add(family)
        return sorted(names, key=len, reverse=True)

    @staticmethod
    def _blind(text: str, names: list) -> str:
        """Remove any model identity a model wrote into its own answer before a judge reads it.

        A model that signs itself ("as gpt-oss-20b, I would...") would hand the judge the mapping the
        labels exist to hide. The run record keeps the raw text; only what travels to a reviewer or a
        judge is scrubbed, and the scrub is longest-name-first so "gpt-oss-20b" goes before "gpt".
        """
        import re
        out = str(text or "")
        for name in names:
            if len(name) < 4:
                continue
            # Whole tokens only: "qwen" must go, "consequently" must not lose its middle.
            out = re.sub(r"(?<![A-Za-z0-9_])" + re.escape(name) + r"(?![A-Za-z0-9_])",
                         "[model name removed]", out, flags=re.IGNORECASE)
        return out

    def _block(self, rows: list, blinded: bool, prefix: str = "Answer") -> tuple[str, dict]:
        order = list(rows)
        # Two independent shuffles: one decides the order the answers are presented in, the other
        # decides which label each answer carries. One shuffle for both would make "first presented"
        # and "label A" the same fact, and a judge that learns one learns the other.
        label_pool = list(LABELS[:len(order)])
        if blinded:
            self.rng.shuffle(order)
            self.rng.shuffle(label_pool)
        labels, parts = {}, []
        names = self._names_in_play(getattr(self, "_specs_in_play", []))
        for i, row in enumerate(order):
            label = f"{prefix} {label_pool[i]}" if blinded else row["model"]
            labels[label] = row["model"]
            body = self._blind(row["output"], names) if blinded else row["output"]
            parts.append(f"### {label}\n{body}")
        return "\n\n".join(parts), labels

    def _ask(self, spec, messages, purpose) -> dict:
        return self.panel._call(spec, messages, purpose)

    def _ceiling_partial(self, base: dict, reviews: list, settings: "ArenaSettings") -> dict:
        """What an arena run has to show if a person stops it: its spend, not its verdict."""
        record = dict(base)
        record["arena"] = {"settings": {"blinded": settings.blinded, "batched": settings.batched},
                           "calls": len(self.panel._spend), "reviews": reviews, "partial": True,
                           "note": "the person stopped this run; no verdict was made"}
        return record

    @staticmethod
    def _parse(text: str) -> dict:
        try:
            return json.loads(text[text.find("{"):text.rfind("}") + 1])
        except Exception:
            return {}

    # ---- the review step -------------------------------------------------
    def _review(self, spec, answered: list, messages: list, settings: ArenaSettings) -> tuple[list, dict]:
        others = [r for r in answered if r["model"] != spec.name]
        if not others:
            return [], {}
        if settings.batched:
            block, labels = self._block(others, settings.blinded)
            prompt = (f"You are reviewing {len(others)} answers to the same request.\n\n"
                      f"Answers:\n{block}\n\n--- end of answers ---\n\n"
                      f"Score every answer 0-10 for correctness and usefulness. Reply with JSON only:\n"
                      f'{{"reviews": [{{"answer": "<label>", "score": <int>, "strengths": "...", "weaknesses": "..."}}]}}')
            out = self._ask(spec, list(messages) + [{"role": "user", "content": prompt}], f"review by {spec.name}")
            parsed = self._parse(out.get("output", ""))
            reviews = []
            for row in parsed.get("reviews") or []:
                key = _normalise(row.get("answer"), labels)
                if key is None:
                    continue
                reviews.append({"reviewer": spec.name, "target": labels[key], "label": key,
                                "score": row.get("score"), "strengths": row.get("strengths", ""),
                                "weaknesses": row.get("weaknesses", ""), "mode": "batched",
                                "blinded": settings.blinded, "started_at": out.get("started_at"),
                                "finished_at": out.get("finished_at"), "latency_ms": out.get("latency_ms"),
                                "raw": out.get("output", ""), "error": out.get("error")})
            if not reviews:
                reviews.append({"reviewer": spec.name, "target": None, "label": None, "score": None,
                                "strengths": "", "weaknesses": "", "mode": "batched",
                                "blinded": settings.blinded, "started_at": out.get("started_at"),
                                "finished_at": out.get("finished_at"), "latency_ms": out.get("latency_ms"),
                                "raw": out.get("output", ""),
                                "error": out.get("error") or "review reply was not parseable JSON"})
            return reviews, {"phase": "review", "reviewer": spec.name, "mode": "batched", "map": labels}
        reviews = []
        for target_row in others:
            block, labels = self._block([target_row], settings.blinded)
            prompt = ("Score this answer 0-10 for correctness and usefulness and name its strengths and weaknesses.\n\n"
                      f"Answer:\n{block}\n\n--- end of answer ---\n\n"
                      f'Reply with JSON only: {{"score": <int>, "strengths": "...", "weaknesses": "..."}}')
            out = self._ask(spec, list(messages) + [{"role": "user", "content": prompt}],
                            f"review {target_row['model']} by {spec.name}")
            parsed = self._parse(out.get("output", ""))
            reviews.append({"reviewer": spec.name, "target": target_row["model"], "label": list(labels)[0],
                            "score": parsed.get("score"), "strengths": parsed.get("strengths", ""),
                            "weaknesses": parsed.get("weaknesses", ""), "mode": "pairwise",
                            "blinded": settings.blinded, "started_at": out.get("started_at"),
                            "finished_at": out.get("finished_at"), "latency_ms": out.get("latency_ms"),
                            "raw": out.get("output", ""),
                            "error": out.get("error") or (None if parsed else "review reply was not parseable JSON")})
        return reviews, {"phase": "review", "reviewer": spec.name, "mode": "pairwise",
                         "map": {r["label"]: r["target"] for r in reviews if r["label"]}}

    # ---- the whole arena -------------------------------------------------
    def run(self, specs: list, messages: list, purpose: str, *, blinded: bool = True, batched: bool = True,
            judge=None, stop_key: str | None = None) -> dict:
        if len(specs) not in (3, 5):
            raise ValueError("The arena takes exactly 3 or 5 models.")
        settings = ArenaSettings(blinded=blinded, batched=batched)
        self._specs_in_play = list(specs)
        base = self.panel.run(specs, messages, purpose, stop_key=stop_key)
        answered = [r for r in base["results"] if not r["error"] and r["output"]]
        if len(answered) < 2:
            raise RuntimeError("Fewer than two models answered; nothing to review.")

        reviews, maps = [], []
        for spec in specs:
            if any(r["model"] == spec.name and not r["error"] for r in answered):
                with self.panel.stop_guard(lambda: self._ceiling_partial(base, reviews, settings),
                                           event="arena_stopped_by_person"):
                    got, label_map = self._review(spec, answered, messages, settings)
                reviews.extend(got)
                if label_map:
                    maps.append(label_map)

        totals = {r["model"]: [] for r in answered}
        for row in reviews:
            if row["target"] in totals and isinstance(row["score"], (int, float)):
                totals[row["target"]].append(float(row["score"]))
        ranking = sorted(answered, key=lambda r: (sum(totals[r["model"]]) / len(totals[r["model"]]) if totals[r["model"]] else -1),
                         reverse=True)
        strongest = ranking[0]

        # the judge sees answers and critiques anonymised too, and answers in labels
        answer_block, answer_labels = self._block(answered, settings.blinded)
        reverse = {v: k for k, v in answer_labels.items()}
        if settings.blinded:
            reviewers = [r["model"] for r in answered]
            self.rng.shuffle(reviewers)
            reviewer_labels = {name: f"Reviewer {LABELS[i]}" for i, name in enumerate(reviewers)}
        else:
            reviewer_labels = {r["model"]: r["model"] for r in answered}
        critique_lines = []
        for row in reviews:
            if row["target"] is None:
                continue
                names = self._names_in_play(self._specs_in_play)
                strengths = self._blind(row["strengths"], names) if settings.blinded else row["strengths"]
                weaknesses = self._blind(row["weaknesses"], names) if settings.blinded else row["weaknesses"]
                # No score and no ranking here, deliberately: a judge handed the review numbers stops
                # being a second opinion and starts agreeing with the reviews. The scores stay in the
                # run record, where a person reads them, and never reach the judge.
                critique_lines.append(
                    f"- {reviewer_labels.get(row['reviewer'], 'Reviewer')} on {reverse.get(row['target'], 'an answer')}: "
                    f"strengths: {strengths or '-'}; weaknesses: {weaknesses or '-'}")
        contestant_names = {spec.name for spec in specs}
        if judge is not None and judge.name in contestant_names:
            # The rule, enforced where it can be broken: a model in the run may never hold the chair.
            raise ValueError(
                "A contestant may not judge: %r is in this run. Offer a model outside the competition, "
                "or run without a judge - the run is then recorded as incomplete rather than decided."
                % (judge.name,))
        judge_spec = judge
        judge_role = "outside the competition" if judge is not None else "none available"
        verdict_prompt = (f"These answers respond to the same request. Decide which one wins and why.\n\n"
                          f"{answer_block}\n\n--- end of answers ---\n\nCritiques:\n" + ("\n".join(critique_lines) or "- none") +
                          f'\n\nReply with JSON only: {{"winner": "<label>", "reasons": "...", "ranking": ["<label>", ...]}}')
        if judge_spec is not None:
            with self.panel.stop_guard(lambda: self._ceiling_partial(base, reviews, settings),
                                       event="arena_stopped_by_person"):
                verdict = self._ask(judge_spec, list(messages) + [{"role": "user", "content": verdict_prompt}],
                                    f"judge ({judge_spec.name})")
        else:
            verdict = {"output": ""}
        parsed = self._parse(verdict.get("output", ""))
        winner_label = _normalise(parsed.get("winner"), answer_labels)
        winner = answer_labels.get(winner_label) if winner_label else None

        # Every block of answers is shuffled on its own, so a label means something only inside the
        # block it was made for: "Answer A" in a reviewer's block and "Answer A" in the judge's block
        # are different models by design, and comparing them would invent a conflict on every run.
        # The consistency that does mean something is inside the judge's own map: a label the judge
        # names that its map does not hold cannot be resolved, and then no winner is named.
        conflicts = []
        if winner_label is None and (parsed.get("winner") or "").strip():
            conflicts.append({"label": parsed.get("winner"), "judge_map_says": None,
                              "another_map_says": None,
                              "why": "the judge named a label its own map does not hold"})

        if judge_spec is None:
            # No judge outside the competition: the run is incomplete, and it says so rather than
            # letting a contestant award itself the prize.
            winner = None
            winner_label = None

        if judge_spec is None:
            winner_status = "incomplete"
            reasons = ("No judge outside the competition was available, and a contestant may not "
                       "judge, so this run names no winner.")
        elif conflicts:
            winner_status = "undeterminable"
            winner = None
            reasons = ("The judge named a label its own map cannot resolve, so no winner is named "
                       "rather than a guessed one.")
        elif winner is None:
            winner_status = "undeterminable"
            reasons = parsed.get("reasons") or "no model could be named from the judge's reply"
        else:
            winner_status = "decided"
            reasons = parsed.get("reasons") or "the judge gave no reasons"
        judge_ranking = [answer_labels.get(_normalise(x, answer_labels)) for x in (parsed.get("ranking") or [])]
        judge_ranking = [x for x in judge_ranking if x]

        # A review whose reply did not parse is a missing measurement, not a zero, so it is counted
        # and named rather than folded into an average.
        review_failures = [{"reviewer": r["reviewer"], "raw": r.get("raw", ""),
                            "why": r.get("error") or "no score in the reply"}
                           for r in reviews if r["target"] is None or r.get("score") is None
                           or r.get("error")]
        reviews_expected = (len(answered) - 1) * len(answered) if batched else len(answered) * (len(answered) - 1)

        table = []
        for row in base["results"]:
            mine = totals.get(row["model"], [])
            usage = row.get("tokens") or {}
            table.append({"model": row["model"], "status": row.get("status"), "started_at": row.get("started_at"),
                          "finished_at": row.get("finished_at"), "latency_ms": row.get("latency_ms"),
                          "tokens": row.get("tokens"), "tokens_total": usage.get("total_tokens"),
                          "artifact_path": row.get("artifact_path") or "",
                          "reviews_received": len(mine),
                          "reviews_expected": reviews_expected // max(len(answered), 1) if answered else 0,
                          "review_average": round(sum(mine) / len(mine), 2) if mine else None,
                          "review_average_says": ("an average of %d reviews" % len(mine)) if mine
                                                 else "no review scored this answer, so there is no average",
                          "critiques": [{"reviewer": r["reviewer"], "score": r["score"],
                                         "strengths": r["strengths"], "weaknesses": r["weaknesses"]}
                                        for r in reviews if r["target"] == row["model"]],
                          "strengths": _unique([r["strengths"] for r in reviews if r["target"] == row["model"] and r["strengths"]]),
                          "weaknesses": _unique([r["weaknesses"] for r in reviews if r["target"] == row["model"] and r["weaknesses"]]),
                          "error": row.get("error")})

        spend = self.panel.spend_summary()
        record = dict(base)
        record.update({"status": "awaiting_approval",
                       "arena": {"settings": {"blinded": blinded, "batched": batched},
                                 "calls": len(base["results"]) + (len(specs) if batched else len(reviews)) + 1,
                                 "reviews": reviews,
                                 "reviews_expected": reviews_expected,
                                 "review_failures": review_failures,
                                 "label_maps": {"answers": answer_labels, "reviewers": reviewer_labels,
                                                "reviews": maps},
                                 "ranking": [r["model"] for r in ranking],
                                 "strongest": strongest["model"],
                                 "judge": {"model": getattr(judge_spec, "name", None),
                                           "role": judge_role,
                                           "label_map_used": answer_labels,
                                           "label_map_note": ("the map the verdict was resolved through; "
                                                              "each reviewer's map is its own block and is not "
                                                              "comparable with this one"),
                                           "label_conflicts": conflicts,
                                           "input": verdict_prompt,
                                           "saw_review_scores": False,
                                           "winner": winner, "winner_status": winner_status,
                                           "winner_label": winner_label, "reasons": reasons,
                                           "ranking": judge_ranking,
                                           "started_at": verdict.get("started_at"),
                                           "finished_at": verdict.get("finished_at"),
                                           "raw": verdict.get("output", "")},
                                 "executed": None},
                       "table": table,
                       "table_markdown": _markdown(table, {"winner": winner, "strongest": strongest["model"],
                                                           "status": winner_status}),
                       "tokens_total": spend["tokens"]["total"],
                       "decision": None,
                       "spend": spend})
        path = self.panel._write(record)
        self.panel.runlog.append({"event": "arena_labels", "run_id": record["run_id"],
                                  "answers": answer_labels, "reviewers": reviewer_labels,
                                  "note": "anonymous label -> real model; local only, never sent to a model"})
        for failure in review_failures:
            self.panel.runlog.append({"event": "arena_review_unparsed", "run_id": record["run_id"],
                                      "reviewer": failure["reviewer"], "why": failure["why"],
                                      "raw": failure["raw"][:400]})
        self.panel.runlog.append({"event": "arena_complete", "run_id": record["run_id"], "purpose": purpose,
                                  "settings": record["arena"]["settings"], "calls": record["arena"]["calls"],
                                  "strongest": record["arena"]["strongest"], "winner": winner,
                                  "winner_status": winner_status, "judge": getattr(judge_spec, "name", None),
                                  "judge_role": judge_role, "review_failures": len(review_failures),
                                  "status": "awaiting_approval", "file": str(path),
                                  "calls_made": spend["calls"], "tokens": spend["tokens"]["total"]})
        self.panel._index(record)
        return record


def _unique(items: list) -> list:
    seen, out = set(), []
    for item in items:
        key = str(item).strip().lower()
        if key and key not in seen:
            seen.add(key); out.append(item)
    return out


def _markdown(table: list, result: dict) -> str:
    head = ("| model | start | finish | latency ms | tokens | reviews | avg | strengths | weaknesses |\n"
            "|---|---|---|---|---|---|---|---|---|")
    rows = []
    for r in table:
        tokens = (r.get("tokens") or {}).get("total_tokens") if isinstance(r.get("tokens"), dict) else r.get("tokens")
        rows.append("| {} | {} | {} | {} | {} | {} | {} | {} | {} |".format(
            r["model"], r.get("started_at", ""), r.get("finished_at", ""), r.get("latency_ms", ""), tokens or "",
            r.get("reviews_received", 0), r.get("review_average", ""),
            "; ".join(r.get("strengths") or [])[:160], "; ".join(r.get("weaknesses") or [])[:160]))
    if result.get("status") in ("undeterminable", "incomplete") or not result.get("winner"):
        tail = (f"\n\nWinner: {result.get('status') or 'undeterminable'} "
                f"(strongest by review: {result['strongest']}). "
                f"Nothing executed: awaiting your approval.")
    else:
        tail = f"\n\nWinner: {result['winner']} (strongest by review: {result['strongest']}). Nothing executed: awaiting your approval."
    return "\n".join([head] + rows) + tail
