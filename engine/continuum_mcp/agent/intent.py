"""What a message asks for, decided before a model is asked to decide it.

A 1.7B local model asked "ارسم موديل من الرسمة" answers with a paragraph about how one might
draw a model. It is not being difficult: tool calling is the part of the job these models are
worst at, and the tool surface costs a third of its context before the question arrives.

So the four things a person asks for most often in this application are read here, from the
words themselves, and done: a drawing becomes a model, a model is checked, a model is written
back out, and a drawing is opened. Everything else is left alone - this is a shortcut, not a
replacement, and a message it does not recognise costs nothing because the model never sees it
twice.

Nothing here writes to a file on its own. A write tool is proposed in Arabic with the exact
thing it will do, and it runs on the person's next message only if that message agrees.
"""
from __future__ import annotations

import json
import os
import re

# The verbs, in the words people actually type. Arabic first, because that is what he writes;
# the English is there for the same reason the interface has both.
_VERBS = (
    # Opening a drawing comes first, and it is the one read. "افتح الملف plan.dwg وقولي فيه إيه"
    # names a file that is on disk and asks what is in it - there is nothing to decide. On 20
    # December the 0.6B answered that sentence without calling a tool in one run and called
    # dwg.inspect in another, which is what a small model does with a decision it should never
    # have been given.
    ("inspect", (r"\bافتح\b", r"\bاقرا\b", r"\bاقرأ\b", r"\bوريني\b", r"\bقولي\b",
                 r"\binspect\b", r"\bopen\b", r"\bread\b")),
    ("verify", (r"\bافحص\b", r"\bافحصلي\b", r"\bتحقق\b", r"\bراجع\b", r"\bverify\b", r"\bcheck\b")),
    ("build", (r"\bارسم\b", r"\bارسملي\b", r"\bابني\b", r"\bاعمل موديل\b", r"\bحوّل\b",
               r"\bbuild\b", r"\bmodel\b")),
    ("export", (r"\bصدّر\b", r"\bصدر\b", r"\bطلّع\b", r"\bdxf\b", r"\bexport\b")),
)

# Which tool each intent runs, and whether that tool changes a file.
_TOOLS = {
    "inspect": {"tool": "dwg.inspect", "writes": False},
    "verify": {"tool": "model_verify", "writes": False},
    "build": {"tool": "geometry_to_model", "writes": True},
    "export": {"tool": "model_to_dxf", "writes": True},
}

# The screen commands, in the words people type. Each one names a row of the command table -
# this layer is the understanding, not the source: `actions.py` decides what exists, what it
# takes and whether it writes, and every row there is callable whether or not a phrase here
# reaches it.
_UI = (
    ("diag.selfcheck", {}, (r"افحص التطبيق", r"\bselfcheck\b", r"\bself-check\b")),
    # A command, not a word. "settings.json فيه إيه" is a question about a file and must stay
    # one, so the name of the place only counts when a verb puts the person there, or when the
    # message is nothing but the place.
    ("screen.show", {"screen": "core"},
     (r"(روح|افتح|وديني|خدني|open|go to|take me to)\s*(ال)?(كور|نواة)",
      r"^\s*(الكور|النواة|core)\s*[.!]?\s*$")),
    ("screen.show", {"screen": "settings"},
     (r"(افتح|روح|وديني|open|go to)\s*(ال)?إعدادات",
      r"^\s*(الإعدادات|settings)\s*[.!]?\s*$")),
    ("screen.show", {"screen": "log"},
     (r"(افتح|وريني|روح|open|show me)\s*(ال)?سجل", r"^\s*(السجل|log|logs)\s*[.!]?\s*$")),
    ("screen.show", {"screen": "reports"},
     (r"(افتح|وريني|open|show me)\s*(ال)?تقارير", r"^\s*(التقارير|reports)\s*[.!]?\s*$")),
    ("lang.set", {"lang": "en"},
     (r"(حوّل|حول|خلي|خليها|اعمل|غيّر|غير|switch|make|change|set)\b[^.]*إنجليزي",
      r"\bin english\b", r"^\s*(english|en)\s*[.!]?\s*$")),
    ("lang.set", {"lang": "ar"},
     (r"(حوّل|حول|خلي|خليها|اعمل|غيّر|غير|switch|make|change|set)\b[^.]*عربي",
      r"\bin arabic\b", r"^\s*(عربي|arabic|ar)\s*[.!]?\s*$")),
)

# What the person is asked before a write, in the words they will read. It names the file and
# what happens to it, because "are you sure" is not a question anyone can answer.
_CONFIRM = {
    "build": "هبني موديل من الرسمة دي: {what}. تحب أنفّذ؟",
    "export": "هكتب الموديل ده في ملف DXF: {what}. تحب أنفّذ؟",
}

# The drawing reader's own refusals, in the words the person reads. Each one says what happened
# and what to do next; a code with no sentence here falls back to the reader's own message.
_REFUSAL_SAID = {
    "dwg_no_converter": "المحوّل بتاع ملفات DWG مش موجود على الجهاز، فمش قادر أقرا الرسمة دي. "
                        "سطّب المحوّل أو صدّر الرسمة DXF وابعتها.",
    "no_elements": "قرأت الرسمة ومالقيتش فيها حيطان ولا أعمدة، فمفيش موديل أبنيه منها. "
                   "اتأكد إن الرسمة اللي فيها الشغل هي اللي فتحتها.",
    "read_failed": "الرسمة فيها حاجة مش سليمة فمش قادر أقراها. جرّب تصدّرها DXF من البرنامج اللي عملتها بيه.",
    "not_found": "مش لاقي الرسمة دي على الجهاز. اتأكد من المسار وأجرّب تاني.",
    "unsupported_format": "الامتداد ده مش من اللي بقراه. ابعتها DWG أو DXF.",
    "dwg_convert_failed": "حاولت أحوّل الرسمة ومانفعش. جرّب تصدّرها DXF من البرنامج اللي عملتها بيه.",
}

_ASK_FOR_DRAWING = ("ارسم موديل من أنهي رسمة؟ ابعتها هنا في الشات، أو اكتب مسارها "
                    "(مثل C:\\مشروع\\plan.dwg) وأنا أبنيها.")

_YES = re.compile(r"^\s*(نفّذ|نفذ|موافق|أيوه|ايوه|أيوة|تمام|ماشي|يلا|ok|okay|yes|go|do it)\b",
                  re.I)


def _path_in(text: str) -> str:
    """A path the message itself names, or the attachment the engine already saved."""
    found = re.search(r"(/[^\s\"']+\.(?:dxf|dwg|rvt))", text or "", re.I)
    if found:
        return found.group(1)
    # A bare file name counts when it is a drawing: "افتح الملف example_r14.dwg وقولي فيه إيه"
    # names a drawing the person is looking at, and on 20 December the 0.6B answered it without
    # calling a tool in one run and called dwg.inspect in another. Nothing is resolved or guessed
    # here - the name travels as written and the reader refuses by name if it is not there, which
    # is a sentence the person can act on and a model's paragraph is not.
    bare = re.search(r"([^\s\"'/]+\.(?:dxf|dwg|rvt))\b", text or "", re.I)
    return bare.group(1) if bare else ""


def detect(message: str, *, attachment_path: str = "", open_drawing: str = "") -> dict | None:
    """The intent in one message, or None when it is not one of ours.

    A message has to carry a verb AND something to act on - a path in the text or a drawing
    attached to it. "ارسم" alone is a wish, and answering it with a tool that has no file is
    worse than letting the model talk.
    """
    text = str(message or "")
    lowered = text.lower()
    path = _path_in(text) or str(attachment_path or "")
    # A picture is a picture even with a drawing on the page. «ارسم صورة قطة» carries the same
    # verb as «ارسم موديل», so an open drawing must not turn it into a build: the picture chain
    # owns that sentence, and this layer says so before the open drawing becomes a path.
    from ..images import wants_image

    if wants_image(text, drawing_attached=bool(path)):
        return None
    # The drawing the Core page has open is the drawing the sentence is about when it names none
    # of its own: «ارسم موديل» on a screen showing a plan is that plan, and asking which one is a
    # question with one answer.
    from_open = False
    if not path and open_drawing:
        path = str(open_drawing)
        from_open = True
    if not path:
        # A build asked for with no drawing named is still a build: «ارسم موديل» is the sentence
        # a person types most, and with no path it used to fall through to the picture branch on
        # the word «ارسم» and come back as an image_intent with no text. The verb is ours, so the
        # answer is ours: say which drawing, in Arabic, instead of handing it to a picture.
        from ..images import names_a_model

        if names_a_model(text):
            for intent, patterns in _VERBS:
                if intent != "build":
                    continue
                if any(re.search(p, lowered if p.isascii() else text) for p in patterns):
                    return {"intent": "build", "kind": "ask", "writes": False, "path": "",
                            "arguments": {}, "said": _ASK_FOR_DRAWING}
        return None
    for intent, patterns in _VERBS:
        if intent == "inspect" and not _is_drawing(path):
            # "افتح الملف" is also how a person opens a Python file or a log. Only a drawing is
            # this layer's business; everything else stays with the model, which can talk.
            continue
        if any(re.search(p, lowered if p.isascii() else text) for p in patterns):
            spec = _TOOLS[intent]
            args = _arguments(intent, path)
            # The run log names the route that ran. A build goes through the Core page's own
            # reader, not through geometry_to_model, and a log line that says otherwise is a
            # number nobody can check against what happened.
            tool = "core_geometry" if intent == "build" else spec["tool"]
            return {"intent": intent, "tool": tool,
                    # A build reads the drawing and puts the model it makes on the Core page -
                    # the same read that page does by itself when the drawing is opened. It
                    # writes nothing of the person's, so it is not gated as a write; a verify
                    # reads, and an export is still a write with its own question.
                    "writes": spec["writes"] and intent == "export",
                    "path": path, "arguments": args, "open_drawing": from_open,
                    "question": _CONFIRM.get(intent, "{what}").format(what=path)}
    return None


def detect_ui(message: str) -> dict | None:
    """A screen command in one message, or None when the message is not one.

    No file is involved, so unlike the file intents this needs nothing but the words. It is
    checked before the model sees the message, because "روح الكور" is four words a 1.7B
    answers with an offer to help. What comes back is a row name and its arguments; what the
    row does is the table's business.
    """
    from .actions import get as _row

    text = str(message or "")
    for action, args, patterns in _UI:
        if any(re.search(p, text.lower() if p.isascii() else text) for p in patterns):
            row = _row(action)
            if row is None:
                continue
            return {"intent": action, "kind": "ui", "writes": bool(row[2]),
                    "ui": {"action": action, "args": dict(args)}}
    return None


_DRAWING_EXTENSIONS = (".dwg", ".dxf", ".rvt")


def _is_drawing(path: str) -> bool:
    return str(path or "").lower().endswith(_DRAWING_EXTENSIONS)


def _arguments(intent: str, path: str) -> dict:
    if intent == "inspect":
        return {"dwg_path": path}
    if intent == "verify":
        return {"model_path": path}
    if intent == "build":
        return {"entities_path": path}
    if intent == "export":
        return {"dxf_path": path.rsplit(".", 1)[0] + ".dxf"}
    return {}


def confirms(message: str) -> bool:
    """Whether this message is the person saying yes to the question they were just asked."""
    return bool(_YES.match(str(message or "")))


def run(app, plan: dict, *, session_id: str = "") -> dict:
    """Run the plan, or ask first when it writes.

    Returns {"handled": bool, "said": str, "result": dict}. `handled` means the engine answered
    and the model is not needed; False means the message was not ours after all.
    """
    from .chat_tools import execute_call
    if plan.get("kind") == "ask":
        # Nothing to run: the plan has no drawing yet, so the answer is the question that gets
        # one. Not stored as pending - there is nothing to confirm until a file is named.
        return {"handled": True, "asked": True, "said": plan.get("said") or _ASK_FOR_DRAWING,
                "result": {}}
    if plan.get("kind") == "ui":
        return _run_ui(app, plan)
    if plan.get("intent") == "build":
        # The build is the Core page's own read, run here so the sentence does the thing instead
        # of describing it: one drawing in, one model out, and the page opens on that drawing so
        # what he asked for is what he sees. `geometry_to_model` wanted entities JSON, which a
        # .dwg is not - it answered "the tool did not reply" for every drawing he owns.
        from ..core_geometry import GeometryRefused, read_drawing

        try:
            got = read_drawing(str(plan.get("path") or ""))
        except GeometryRefused as refused:
            return {"handled": True, "asked": False, "result": {"ok": False, "code": refused.code},
                    "said": _REFUSAL_SAID.get(refused.code) or refused.message}
        counts = got.get("counts") or {}
        height = (got.get("wall_height") or {}).get("value") or 0
        said = ("بنيت الموديل من {name}: {walls} حيطة، {opening} فتحة، {column} عمود. "
                "الارتفاع {height:.1f} م — مفترض، الرسمة مالهاش ارتفاع. فتحته في الكور.").format(
                    name=os.path.basename(str(plan.get("path") or "")),
                    walls=counts.get("walls", 0), opening=counts.get("openings", 0),
                    column=counts.get("columns", 0), height=float(height) / 1000.0)
        return {"handled": True, "asked": False, "result": got, "said": said,
                "ui": {"action": "open_drawing", "value": str(plan.get("path") or "")}}
    registry = app.chat_tools()
    if plan.get("writes") and not plan.get("confirmed"):
        # The gate: nothing that changes a file runs from one message. The question names the
        # file and the operation, and the next message is the answer.
        return {"handled": True, "said": plan["question"], "result": {}, "asked": True}
    call = {"function": {"name": plan["tool"], "arguments": json.dumps(plan["arguments"])}}
    out = execute_call(registry, call, allow_writes=bool(plan.get("confirmed")))
    said = _say(plan, out)
    answer = {"handled": True, "said": said, "result": out, "asked": False}
    # A drawing the engine just wrote is a drawing the window can show. The path is the one
    # the plan wrote - derived from the attachment the person sent, never from a model's
    # sentence - and it is sent only when that file is really there.
    written = str(plan["arguments"].get("dxf_path") or "")
    if plan["intent"] == "export" and out.get("ok") and written and os.path.isfile(written):
        answer["ui"] = {"action": "open_drawing", "value": written}
    return answer


def _say(plan: dict, out: dict) -> str:
    """The answer in Arabic, saying what happened or what to do about it."""
    if not out.get("ok"):
        content = out.get("content") or ""
        try:
            body = json.loads(content)
        except ValueError:
            body = {}
        code = str(body.get("error") or body.get("code") or "")
        hint = {
            "approval_required": "الأداة دي بتغيّر ملف، ومحتاجة موافقتك الأول. قول «نفّذ» وأنا أعملها.",
            "bad_polygon": "الشكل اللي في الرسمة مش مقفول، فمش قادر أبني منه موديل. صلّح الشكل وأجرّب تاني.",
            "not_found": "مش لاقي الملف ده على الجهاز. اتأكد من المسار وأجرّب تاني.",
            "sculta_missing": "محرك المجسمات مش متسطّب على الجهاز، فمش قادر أبني مجسم.",
        }.get(code, "الأداة مردّتش. جرّب تاني، ولو اتكرر ابعتلي المسار اللي بتحاول تشتغل عليه.")
        return hint
    if plan["intent"] == "inspect":
        # The sentence carries the file and the count the reader returned. An answer that says
        # only "the details are on the screen" makes the person open the screen to learn what
        # they asked in one sentence.
        try:
            body = json.loads(out.get("content") or "{}")
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        elements = body.get("elements")
        route = str(body.get("route") or "")
        name = os.path.basename(str(plan.get("path") or ""))
        if elements is None:
            return (f"قرأت الرسمة {name}، والتفاصيل في الشاشة." if name
                    else "قرأت الرسمة، والتفاصيل في الشاشة.")
        parts = f"قرأت الرسمة {name}: {elements} عنصر" if name else f"قرأت الرسمة: {elements} عنصر"
        if route:
            parts += f"، اتقرأت بـ{route}"
        return parts + ". التفاصيل في الشاشة."
    if plan["intent"] == "verify":
        return "فحصت الموديل، والنتيجة في التفاصيل."
    if plan["intent"] == "build":
        return "بنيت الموديل من الرسمة."
    if plan["intent"] == "export":
        return f"كتبت الملف: {plan['arguments'].get('dxf_path', '')}"
    return "تم."


def _run_ui(app, plan: dict) -> dict:
    """Answer a screen command through the command table, which owns what it means."""
    from .actions import command as _command

    ui = dict(plan.get("ui") or {})
    answer = _command(str(ui.get("action") or ""), dict(ui.get("args") or {}))
    out = {"handled": True, "asked": False, "result": answer, "said": answer.get("said") or ""}
    if answer.get("ui"):
        out["ui"] = answer["ui"]
    return out
