"""What the local model did while the network was gone, written down for review.

His words (23 Dec): «كل خطوه متسجله عشان لم المزودين والاتصال يرجع يقدرو يراجعو الشغل». A step
is one local answer: when it happened, what was asked, what went in, what came out, whether it
worked, and whether it needs a provider's review. This is a work record, not a debug log - the
daily Markdown file is meant to be read by a person, and the JSONL beside it carries the same
facts for a program.

Three rules hold here.

Nothing that looks like a key is written. Every field passes through `mask` before it is stored:
a review file that carries a key is a leak with a schedule, and the record is meant to be sent
to a provider.

The record is also a report. The day's file is written into the app's reports folder as well, so
it shows in the Reports tab rather than only on the disk - a record nobody can find is not a
record.

A step says who it stood in for. `provider_hint` names the provider that would have answered if
the network had been there, so "the provider reviews its own work" is possible; `resumed_at` is
written when the connection comes back, so a reviewer knows the stretch of work they are reading
has ended.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

LOCAL_REVIEW_DIR = "local_review"
MARKDOWN_NAME = "review-{day}.md"
JSONL_NAME = "steps-{day}.jsonl"
REPORT_NAME = "{day}-local-review.json"

# What a key looks like in the wild. A review file is meant to be handed to a provider, so the
# masking is not a nicety: it runs on every field, on the way in, before anything is written.
_PATTERNS = (
    re.compile(r"(?<![A-Za-z0-9])(sk|rk|pk)-[A-Za-z0-9_\-]{12,}"),  # OpenAI, Anthropic-style
    re.compile(r"(?<![A-Za-z0-9])ghp_[A-Za-z0-9]{20,}"),      # GitHub classic
    re.compile(r"(?<![A-Za-z0-9])github_pat_[A-Za-z0-9_]{20,}"),  # GitHub fine-grained
    re.compile(r"(?<![A-Za-z0-9])AIza[0-9A-Za-z_\-]{20,}"),  # Google
    re.compile(r"(?<![A-Za-z0-9])gsk_[A-Za-z0-9]{20,}"),      # Groq
    re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{10,}"),            # Slack
    re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._\-]{16,}"),      # an Authorization header
    re.compile(r"\b[A-Fa-f0-9]{32,}\b"),                       # a bare long hex secret
)


def mask(text) -> str:
    """The same text with anything key-shaped replaced. Never raises, never returns bytes."""
    out = "" if text is None else str(text)
    for pattern in _PATTERNS:
        if pattern.groups:
            out = pattern.sub(lambda m: f"{m.group(1)} ***", out)
        else:
            out = pattern.sub("***", out)
    return out


def review_dir(data_dir) -> Path:
    return Path(str(data_dir)) / LOCAL_REVIEW_DIR


def reports_dir(data_dir) -> Path:
    return Path(str(data_dir)) / "reports"


def _day(stamp: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(stamp))


def _one_line(text, limit: int = 160) -> str:
    flat = " ".join(str(text or "").split())
    return flat if len(flat) <= limit else flat[:limit].rstrip() + "…"


def record_step(*, data_dir, request: str = "", model: str = "", input_text: str = "",
                output_text: str = "", result: str = "", provider_hint: str = "",
                needs_review: bool = False, offline: bool = True,
                usage: dict | None = None, extra: dict | None = None) -> dict:
    """Write one local step: a line in the day's JSONL, a section in its Markdown, a report.

    Every argument is masked before it is stored. The call never raises: a record that cannot be
    written must not take an answer away from the person who is waiting for it, and the reason
    comes back in the returned dict instead.
    """
    stamp = time.time()
    day = _day(stamp)
    step = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(stamp)),
        "request": mask(_one_line(request, 400)),
        "model": mask(model),
        "input_chars": len(str(input_text or "")),
        "input": mask(_one_line(input_text, 600)),
        "output_chars": len(str(output_text or "")),
        "output": mask(_one_line(output_text, 600)),
        "result": mask(result),
        "offline": bool(offline),
        "provider_hint": mask(provider_hint),
        "needs_review": bool(needs_review),
        "usage": {str(k): v for k, v in (usage or {}).items()},
        "extra": {str(k): mask(v) for k, v in (extra or {}).items()},
    }
    written = {"ok": True, "errors": []}
    folder = review_dir(data_dir)
    try:
        folder.mkdir(parents=True, exist_ok=True)
        with open(folder / JSONL_NAME.format(day=day), "a", encoding="utf-8") as handle:
            handle.write(json.dumps(step, ensure_ascii=False) + "\n")
        _append_markdown(folder / MARKDOWN_NAME.format(day=day), step)
        _write_report(data_dir, day)
    except OSError as exc:
        written["ok"] = False
        written["errors"].append(f"{type(exc).__name__}: {exc}")
    return {"ok": written["ok"], "errors": written["errors"], "step": step, "day": day}


def mark_resumed(*, data_dir, provider_hint: str = "", note: str = "") -> dict:
    """The connection came back: say so in the day's record, with the time it did.

    A reviewer opening the file needs to know where the offline stretch ends - work done with no
    network is work nobody watched, and the line after it is work that a provider could have
    taken. The line is written once per call, never rewritten.
    """
    stamp = time.time()
    day = _day(stamp)
    step = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(stamp)),
        "event": "resumed",
        "resumed_at": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(stamp)),
        "provider_hint": mask(provider_hint),
        "note": mask(note) or "the network is back: what the local model did before this line "
                             "is the work to review",
    }
    folder = review_dir(data_dir)
    try:
        folder.mkdir(parents=True, exist_ok=True)
        with open(folder / JSONL_NAME.format(day=day), "a", encoding="utf-8") as handle:
            handle.write(json.dumps(step, ensure_ascii=False) + "\n")
        _append_markdown(folder / MARKDOWN_NAME.format(day=day), step)
        _write_report(data_dir, day)
    except OSError as exc:
        return {"ok": False, "errors": [f"{type(exc).__name__}: {exc}"], "step": step}
    return {"ok": True, "errors": [], "step": step, "day": day}


def steps(*, data_dir, day: str) -> list:
    """The day's steps, newest last, as they were written."""
    path = review_dir(data_dir) / JSONL_NAME.format(day=day)
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows


def _append_markdown(path: Path, step: dict) -> None:
    if step.get("event") == "resumed":
        block = (f"\n## {step['ts']} - رجع الاتصال\n\n"
                 f"- **resumed_at**: {step['resumed_at']}\n"
                 f"- **المزود**: {step['provider_hint'] or '—'}\n"
                 f"- {step['note']}\n")
    else:
        review = "**محتاجة مراجعة**" if step.get("needs_review") else "مش محتاجة مراجعة"
        block = (f"\n## {step['ts']} - {step['result'] or 'خطوة'}\n\n"
                 f"- **الطلب**: {step['request'] or '—'}\n"
                 f"- **الموديل**: {step['model'] or '—'}\n"
                 f"- **دخل** ({step['input_chars']} حرف): {step['input'] or '—'}\n"
                 f"- **طلع** ({step['output_chars']} حرف): {step['output'] or '—'}\n"
                 f"- **النتيجة**: {step['result'] or '—'} · {review}\n"
                 f"- **المزود المسؤول**: {step['provider_hint'] or '—'}\n")
    if not path.is_file():
        header = (f"# سجل شغل الموديل المحلي - {path.stem.replace('review-', '')}\n\n"
                  "كل خطوة نفّذها الموديل المحلي والجهاز مش على الشبكة، مكتوبة هنا عشان المزود\n"
                  "يراجعها لما الاتصال يرجع. مفيش مفتاح واحد مكتوب في الملف: كل حقل بيتقنّع قبل\n"
                  "ما يتكتب.\n")
        path.write_text(header, encoding="utf-8")
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(block)


def _write_report(data_dir, day: str) -> None:
    """The same day, as a report the app's Reports tab lists.

    The tab reads `<data>/reports/<name>.json` with a title, a question and an answer, so the
    record is written in that shape: a person who opens the tab finds the day's work without
    being told a path.
    """
    rows = steps(data_dir=data_dir, day=day)
    if not rows:
        return
    answered = [r for r in rows if r.get("event") != "resumed"]
    resumed = [r for r in rows if r.get("event") == "resumed"]
    needs = [r for r in answered if r.get("needs_review")]
    question = (f"إيه اللي الموديل المحلي عمله يوم {day} والجهاز مش على الشبكة؟")
    lines = [f"{len(answered)} خطوة محلية" + (f"، منهم {len(needs)} محتاجة مراجعة" if needs else "")]
    if resumed:
        lines.append(f"رجع الاتصال في {resumed[-1].get('resumed_at')}")
    for row in answered:
        lines.append(f"- {row.get('ts')} · {row.get('result') or 'خطوة'} · "
                     f"{row.get('request') or ''} · مخرج {row.get('output_chars', 0)} حرف"
                     + (" · محتاجة مراجعة" if row.get("needs_review") else ""))
    answer = "\n".join(lines)
    folder = reports_dir(data_dir)
    folder.mkdir(parents=True, exist_ok=True)
    payload = {
        "ts": rows[0].get("ts", ""),
        "title": f"سجل الموديل المحلي · {day}",
        "question": question,
        "answer": answer,
        "kind": "local_review",
        "steps": len(answered),
        "needs_review": len(needs),
        "resumed_at": resumed[-1].get("resumed_at") if resumed else "",
    }
    (folder / REPORT_NAME.format(day=day)).write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
