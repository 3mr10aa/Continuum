"""The arena tab, as Amr described it.

Two to eight models on one request with byte-identical input; every model's raw output stored with
its exact start and finish time and latency; then each model reviews the others; then the strongest
model judges the collected replies and says which wins and why. Eight is a full arena: the count
that used to stop at five is the same count the shell draws.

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

# The arena's size is a product decision, not a property of the label string: eight models is the
# panel Amr asked for on 2026-12-16, and one card is not a comparison. `_block` and the reviewer
# labels index into LABELS, which used to stop at H and raise IndexError past it; it carries spare
# letters so widening the panel again is one number here and nothing else. The checks read these
# two constants, so the bound and the labels cannot disagree.
LABELS = "ABCDEFGHIJ"
MIN_ARENA_MODELS = 2
MAX_ARENA_MODELS = 8

# Room for the two steps that are not a chat turn. A reviewer scores seven answers at once and a
# judge ranks eight; with the chat default (512 completion tokens) both were cut off mid-reply, and
# a truncated reply was then read as a model that would not answer. The cap grows with the panel,
# which is exactly the number a five-model panel never needed.
REVIEW_MAX_TOKENS = 2000
JUDGE_MAX_TOKENS = 2400


class PanelSizeError(ValueError):
    """A panel of a length the arena cannot run. Its own type so the HTTP layer can name it
    without matching on the message text."""


class NotEnoughAnswers(RuntimeError):
    """Fewer than two models answered, so there is nothing to review.

    The per-model rows travel with the refusal - status, error and how much text came back -
    so the page can say which model failed and why instead of restating the count.
    """

    def __init__(self, results):
        self.rows = [{"model": r.get("model"), "provider": r.get("provider"),
                      "status": r.get("status"), "error": r.get("error") or "",
                      "output_len": len(r.get("output") or "")} for r in (results or [])]
        answered = sum(1 for r in self.rows if not r["error"] and r["output_len"] > 0)
        super().__init__(f"{answered} of {len(self.rows)} models answered")


@dataclass
class ArenaSettings:
    blinded: bool = True      # a reviewer or judge never learns which model wrote an answer
    batched: bool = True      # one review call per model scoring all the others at once


def _same_spec(row: dict, spec) -> bool:
    """Is this result row the one this spec produced?

    A row carries the spec's *name* in "model" and the id it actually called in
    "model_id". Comparing names was wrong both ways: the app sends a provider's
    display name, so a name never equals a model id, and two cards can carry the
    same display name. Provider plus model id is the pair that identifies a card.
    """
    return row.get("model_id") == getattr(spec, "model", None) and row.get("provider") == getattr(spec, "provider", None)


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
    def _block(self, rows: list, blinded: bool, prefix: str = "Answer",
               numbered: bool = False) -> tuple[str, dict]:
        """The block a model reads. `numbered` labels each answer with the number on
        its card, which is what the person sees in the arena: a verdict that comes
        back as "2" then points at the card they are looking at. Numbers and
        shuffling cannot both hold - a shuffled number is no longer the card's
        number - so a numbered block keeps the draw order, and the anonymity is
        carried by the absence of every name instead of by position."""
        order = list(rows)
        if blinded and not numbered:
            self.rng.shuffle(order)
        labels, parts = {}, []
        for i, row in enumerate(order):
            if numbered:
                card = f"{prefix} {row.get('_card', i + 1)}"
                # The card number is what the person sees, so it stays in the block even
                # when the names are shown: a verdict of "2" has to point at a card. Named
                # mode used to be swallowed here - `numbered` won over `blinded`, so a
                # reviewer never saw a name even when the run asked for names, which is the
                # one thing the setting exists to change.
                label = card if blinded else f"{row['model']} · {card}"
                labels[card] = row["model"]
            elif blinded:
                label = f"{prefix} {LABELS[i]}"
            else:
                label = row["model"]
            labels[label] = row["model"]
            parts.append(f"### {label}\n{row['output']}")
        return "\n\n".join(parts), labels

    def _ask(self, spec, messages, purpose, *, max_tokens: int | None = None) -> dict:
        return self.panel._call(spec, messages, purpose, max_tokens=max_tokens)

    def _judge(self, spec, messages: list, prompt: str, schema: str, *, attempts: int = 2) -> tuple[dict, int]:
        """Ask the judge for its JSON verdict, and enforce the contract instead of hoping for it.

        A reasoning model answers the question in prose and ignores "JSON only" often enough
        that the old code fell back to the review average and stored that as the verdict. The
        schema is restated in its own message and the judge is asked once more; a judge that
        still will not comply comes back as a judge failure with no winner, so the record and
        the surface can say "no verdict" instead of showing a ranking as a decision.
        """
        out, first_text, call_error = {}, "", ""
        for n in range(1, attempts + 1):
            ask = list(messages) + [{"role": "user", "content": prompt}]
            if n > 1 and out:
                ask = ask + [{"role": "assistant", "content": str(out.get("output") or "")[:4000]},
                             {"role": "user", "content":
                              "That reply was not the JSON object asked for. Reply with JSON only, "
                              f"no prose and no code fence, exactly this shape: {schema}"}]
            out = self._ask(spec, ask, f"judge ({spec.name})" if n == 1 else f"judge ({spec.name}) attempt {n}",
                            max_tokens=JUDGE_MAX_TOKENS)
            text = str(out.get("output") or "")
            # A call that failed is not a judge that ignored the schema: a rate limit on the retry
            # would otherwise be reported as the judge refusing to comply.
            if out.get("error") and not text:
                call_error = str(out.get("error"))
            if text and not first_text:
                first_text = text
            parsed = self._parse(text)
            if parsed and (parsed.get("winner") or parsed.get("ranking")):
                return {"parsed": parsed, "output": out, "attempts": n, "call_error": ""}, n
        kept = dict(out)
        # The record keeps the reply that actually said something, not the empty one a failed
        # retry left behind: a judge failure has to be readable afterwards.
        if first_text and not kept.get("output"):
            kept["output"] = first_text
        return {"parsed": {}, "output": kept, "attempts": attempts, "call_error": call_error}, attempts

    @staticmethod
    def _parse(text: str) -> dict:
        """The JSON object in a reply, found even when the model wraps it in prose.

        Slicing from the first "{" to the last "}" takes in every brace in between, so a reply
        that did contain the object came back unparseable as soon as the model wrote a sentence
        around it. Balanced spans are tried in order, and one carrying the keys that were asked
        for wins over one that merely parses.
        """
        spans, depth, start = [], 0, None
        for i, ch in enumerate(str(text or "")):
            if ch == "{":
                if depth == 0:
                    start = i
                depth += 1
            elif ch == "}" and depth:
                depth -= 1
                if depth == 0 and start is not None:
                    spans.append(str(text)[start:i + 1])
        first = None
        for chunk in spans:
            try:
                parsed = json.loads(chunk)
            except Exception:
                continue
            if not isinstance(parsed, dict):
                continue
            if any(k in parsed for k in ("reviews", "winner", "ranking", "score", "scores", "best")):
                return parsed
            first = first or parsed
        return first or {}

    # ---- the review step -------------------------------------------------
    def _review(self, spec, answered: list, messages: list, settings: ArenaSettings,
                card: int = 0) -> tuple[list, dict]:
        others = [r for r in answered if r.get("_card") != card]
        if not others:
            return [], {}
        if settings.batched:
            block, labels = self._block(others, settings.blinded, numbered=True)
            prompt = (f"You are reviewing {len(others)} answers to the same request.\n\n"
                      f"Answers:\n{block}\n\n--- end of answers ---\n\n"
                      f"Score every answer 0-10 for correctness and usefulness. Reply with JSON only:\n"
                      f'{{"reviews": [{{"answer": "<label>", "score": <int>, "strengths": "...", "weaknesses": "..."}}]}}')
            out = self._ask(spec, list(messages) + [{"role": "user", "content": prompt}],
                            f"review by {spec.name}", max_tokens=REVIEW_MAX_TOKENS)
            parsed = self._parse(out.get("output", ""))
            reviews = []
            for row in parsed.get("reviews") or []:
                key = _normalise(row.get("answer"), labels)
                if key is None:
                    continue
                reviews.append({"reviewer": spec.name, "reviewer_key": str(card), "reviewer_card": card,
                                "target": labels[key], "label": key,
                                "target_card": _card_of_label(key, others, labels),
                                "score": row.get("score"), "strengths": row.get("strengths", ""),
                                "weaknesses": row.get("weaknesses", ""), "mode": "batched",
                                "blinded": settings.blinded, "started_at": out.get("started_at"),
                                "finished_at": out.get("finished_at"), "latency_ms": out.get("latency_ms"),
                                "raw": out.get("output", ""), "error": out.get("error")})
            if not reviews:
                reviews.append({"reviewer": spec.name, "reviewer_key": str(card), "reviewer_card": card,
                            "target": None, "label": None, "target_card": None, "score": None,
                                "strengths": "", "weaknesses": "", "mode": "batched",
                                "blinded": settings.blinded, "started_at": out.get("started_at"),
                                "finished_at": out.get("finished_at"), "latency_ms": out.get("latency_ms"),
                                "raw": out.get("output", ""),
                                "error": out.get("error") or "review reply was not parseable JSON"})
            return reviews, {"phase": "review", "reviewer": spec.name, "mode": "batched", "map": labels}
        reviews = []
        for target_row in others:
            block, labels = self._block([target_row], settings.blinded, numbered=True)
            prompt = ("Score this answer 0-10 for correctness and usefulness and name its strengths and weaknesses.\n\n"
                      f"Answer:\n{block}\n\n--- end of answer ---\n\n"
                      f'Reply with JSON only: {{"score": <int>, "strengths": "...", "weaknesses": "..."}}')
            out = self._ask(spec, list(messages) + [{"role": "user", "content": prompt}],
                            f"review {target_row['model']} by {spec.name}", max_tokens=REVIEW_MAX_TOKENS)
            parsed = self._parse(out.get("output", ""))
            reviews.append({"reviewer": spec.name, "reviewer_key": str(card), "reviewer_card": card,
                            "target": target_row["model"], "target_card": target_row.get("_card"),
                            "label": list(labels)[0],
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
            judge=None) -> dict:
        if not MIN_ARENA_MODELS <= len(specs) <= MAX_ARENA_MODELS:
            raise PanelSizeError(f"The arena takes between {MIN_ARENA_MODELS} and {MAX_ARENA_MODELS} models.")
        settings = ArenaSettings(blinded=blinded, batched=batched)
        # No permission gate on the arena: it runs by default, which is his instruction, and
        # the panel records the skip.
        base = self.panel.run(specs, messages, purpose, require_permission=False)
        # The card's own number: the order the person drew, not the order a block happened to be
        # built in. Assigned by position, never by looking the row up again - two cards can hold
        # byte-identical answers, and `index()` would then hand both the first card's number.
        for i, r in enumerate(base["results"], start=1):
            r["_card"] = i
        answered = [r for r in base["results"] if not r["error"] and r["output"]]
        if len(answered) < 2:
            # A typed refusal, not a bare RuntimeError: the page needs to name which models
            # failed and why. An English sentence with a 500 beside it told a person nothing,
            # and this refusal is the one an install with no keys reaches every time.
            raise NotEnoughAnswers(base["results"])

        reviews, maps = [], []
        for card, spec in enumerate(specs, start=1):
            # The row carries the model id; the spec's name is what the provider is
            # called, and the two are different strings. Comparing the row against
            # the name skipped every review whenever a caller passed a display name,
            # which is exactly what the app sends - so the judge was reading
            # "Critiques: none" in a run that had four reviews to read.
            if any(r.get("_card") == card for r in answered):
                got, label_map = self._review(spec, answered, messages, settings, card=card)
                reviews.extend(got)
                if label_map:
                    maps.append(label_map)

        # Keyed by card, not by display name: two cards can carry the same name and their scores
        # would then be merged into one average that belongs to neither.
        totals = {r["_card"]: [] for r in answered}
        for row in reviews:
            if row.get("target_card") in totals and isinstance(row["score"], (int, float)):
                totals[row["target_card"]].append(float(row["score"]))
        ranking = sorted(answered, key=lambda r: (sum(totals[r["_card"]]) / len(totals[r["_card"]]) if totals[r["_card"]] else -1),
                         reverse=True)
        strongest = ranking[0]

        # the judge sees answers and critiques anonymised too, and answers in labels
        answer_block, answer_labels = self._block(answered, settings.blinded, numbered=True)
        reverse = _label_by_card(answer_labels, answered)
        # Keyed by the card's position in the panel, not by provider/model. Two cards can legally
        # carry the same provider and model - the run on 2026-12-17 had exactly that - and keyed by
        # provider/model the second overwrote the first: seven keys for eight reviewers, one label
        # missing and one reviewer unattributable in every critique it wrote.
        answering_cards = sorted({r["_card"] for r in answered})
        order = list(answering_cards)
        if settings.blinded:
            self.rng.shuffle(order)
            reviewer_labels = {str(card): f"Reviewer {LABELS[i]}" for i, card in enumerate(order)}
        else:
            by_card = {r["_card"]: r["model"] for r in answered}
            reviewer_labels = {str(card): f"{by_card.get(card, '')} · card {card}" for card in order}
        critique_lines = []
        for row in reviews:
            if row["target"] is None:
                continue
            critique_lines.append(
                f"- {reviewer_labels.get(str(row.get('reviewer_card')), 'Reviewer')} on {reverse.get(row['target'], 'an answer')}: "
                f"score {row['score']}; strengths: {row['strengths']}; weaknesses: {row['weaknesses']}")
        judge_spec = judge or next((s for s in specs if s.name == strongest["model"]), None)
        schema = '{"winner": "<label>", "reasons": "...", "ranking": ["<label>", ...]}'
        verdict_prompt = (f"These answers respond to the same request. Decide which one wins and why. "
                          f"The number on each answer is the number of its card in the arena.\n\n"
                          f"{answer_block}\n\n--- end of answers ---\n\nCritiques:\n" + ("\n".join(critique_lines) or "- none") +
                          f'\n\nReply with JSON only, and write the JSON object first: no preamble, '
                          f'no explanation before it, exactly this shape: {schema}')
        verdict, judge_attempts = (self._judge(judge_spec, messages, verdict_prompt, schema)
                                   if judge_spec is not None
                                   else ({"parsed": {}, "output": {"output": ""}, "attempts": 0}, 0))
        parsed = verdict["parsed"]
        winner_label = _normalise(parsed.get("winner"), answer_labels)
        judge_ranking = [answer_labels.get(_normalise(x, answer_labels)) for x in (parsed.get("ranking") or [])]
        judge_ranking = [x for x in judge_ranking if x]
        # A verdict is a winner the judge named or a ranking it gave. Anything else is a judge
        # failure that says so: the review average is a ranking, and showing it as the verdict
        # was a fallback dressed up as a decision.
        judged_ok = bool(winner_label) or bool(judge_ranking)
        winner = answer_labels.get(winner_label) if winner_label else (judge_ranking[0] if judge_ranking else None)
        if judged_ok:
            reasons = parsed.get("reasons") or ""
        else:
            failed_call = verdict.get("call_error") or ""
            reasons = (f"no verdict: the judge ({judge_spec.name if judge_spec is not None else 'none'}) "
                       f"did not answer with the required JSON after {judge_attempts} attempt(s)"
                       + (f"; the last call itself failed ({failed_call})" if failed_call else "") +
                       f". The review ranking leads with {strongest['model']}, which is a ranking, not a verdict.")

        table = []
        for row in base["results"]:
            mine = totals.get(row["_card"], [])
            table.append({"model": row["model"], "status": row.get("status"), "started_at": row.get("started_at"),
                          "finished_at": row.get("finished_at"), "latency_ms": row.get("latency_ms"),
                          "tokens": row.get("tokens"), "artifact_path": row.get("artifact_path") or "",
                          "reviews_received": len(mine),
                          "review_average": round(sum(mine) / len(mine), 2) if mine else None,
                          "critiques": [{"reviewer": r["reviewer"], "score": r["score"],
                                         "strengths": r["strengths"], "weaknesses": r["weaknesses"]}
                                        for r in reviews if r.get("target_card") == row["_card"]],
                          "strengths": _unique([r["strengths"] for r in reviews if r.get("target_card") == row["_card"] and r["strengths"]]),
                          "weaknesses": _unique([r["weaknesses"] for r in reviews if r.get("target_card") == row["_card"] and r["weaknesses"]]),
                          "error": row.get("error")})

        record = dict(base)
        record.update({"status": "awaiting_approval",
                       "arena": {"settings": {"blinded": blinded, "batched": batched},
                                 "calls": len(base["results"]) + (len(specs) if batched else len(reviews)) + judge_attempts,
                                 "reviews": reviews,
                                 "label_maps": {"answers": answer_labels, "reviewers": reviewer_labels,
                                                "reviews": maps},
                                 "ranking": [r["model"] for r in ranking],
                                 "strongest": strongest["model"],
                                 "judge": {"model": getattr(judge_spec, "name", None),
                                           "from_contestants": bool(
                                               judge_spec is not None
                                               and any(s.name == judge_spec.name for s in specs)),
                                           "verdict": "judged" if judged_ok else "judge_failed",
                                           "attempts": judge_attempts,
                                           "winner": winner,
                                           "winner_label": winner_label, "reasons": reasons,
                                           "ranking": judge_ranking,
                                           "started_at": verdict["output"].get("started_at"),
                                           "finished_at": verdict["output"].get("finished_at"),
                                           "raw": verdict["output"].get("output", "")},
                                 "executed": None},
                       "table": table,
                       "table_markdown": _markdown(table, {"winner": winner, "strongest": strongest["model"]}),
                       "decision": None})
        path = self.panel._write(record)
        self.panel.runlog.append({"event": "arena_labels", "run_id": record["run_id"],
                                  "answers": answer_labels, "reviewers": reviewer_labels,
                                  "note": "anonymous label -> real model; local only, never sent to a model"})
        self.panel.runlog.append({"event": "arena_complete", "run_id": record["run_id"], "purpose": purpose,
                                  "settings": record["arena"]["settings"], "calls": record["arena"]["calls"],
                                  "strongest": record["arena"]["strongest"], "winner": winner,
                                  "verdict": record["arena"]["judge"]["verdict"],
                                  "status": "awaiting_approval", "file": str(path)})
        self.panel._index(record)
        return record


def _card_of_label(label: str, rows: list, labels: dict):
    """Which card a label stands for.

    A numbered label carries the card number, which is exact even when two cards hold the same
    model. A lettered label does not, so it falls back to the row the label maps to.
    """
    tail = str(label or "").split(" ")[-1]
    if tail.isdigit():
        return int(tail)
    name = labels.get(label)
    return next((r.get("_card") for r in rows if r["model"] == name), None)


def _label_by_card(answer_labels: dict, rows: list) -> dict:
    """card -> the label the judge used for it, so a critique can name the answer by its card."""
    by_card = {}
    for label, name in answer_labels.items():
        card = _card_of_label(label, rows, answer_labels)
        if card is not None:
            by_card[card] = label
    return by_card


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
    if result.get("winner"):
        tail = f"\n\nWinner: {result['winner']} (strongest by review: {result['strongest']}). Nothing executed: awaiting your approval."
    else:
        # No verdict is stated as no verdict. The review average is shown above as a column, not
        # dressed up as the judge's decision.
        tail = (f"\n\nNo verdict: the judge did not answer in the required form. "
                f"The review ranking leads with {result['strongest']}, which is not a verdict. Nothing executed.")
    return "\n".join([head] + rows) + tail
