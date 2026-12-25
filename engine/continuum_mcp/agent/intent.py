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
#: What a screen is called, in every language this layer knows. A language is one entry: add
#: "fr": ("noyau",) to a screen and its name works, with no new pattern to write.
#:
#: The names are the ones the window really has - `actions.py`, SCREENS - and nothing is here
#: for a screen the shell does not draw. A word for a place that does not exist is a promise the
#: press cannot keep.
SCREEN_WORDS = {
    "chat": {"ar": ("المحادثة", "محادثة", "الشات", "شات", "الدردشة"),
             "en": ("chat", "conversation")},
    "workspace": {"ar": ("مساحة العمل", "مساحة", "الملفات", "ملفات", "المستندات"),
                  "en": ("workspace", "files", "documents")},
    "core": {"ar": ("النواة", "نواة", "الكور", "كور", "الرسمة", "الرسم"),
             "en": ("core", "drawing", "drawings")},
    "reports": {"ar": ("التقارير", "تقارير"), "en": ("reports", "report")},
    "keys": {"ar": ("المفاتيح", "مفاتيح", "الحساب", "حساب"),
             "en": ("keys", "account", "profile")},
    "arena": {"ar": ("الساحة", "ساحة", "الأرينا", "ارينا"), "en": ("arena",)},
    "log": {"ar": ("السجل", "سجل", "اللوج"), "en": ("log", "logs")},
    "settings": {"ar": ("الإعدادات", "اعدادات", "الضبط"), "en": ("settings", "preferences")},
    "about": {"ar": ("حول", "عن التطبيق"), "en": ("about",)},
}

#: The words that mean "put me there", by language. `افتح` alone is not enough: the same request
#: arrives as «روح»، «وديني»، «خدني»، «ورّيني».
GO_WORDS = {
    "ar": ("افتح", "افتحلي", "روح", "وديني", "خدني", "وريني", "ورّيني", "اذهب", "انتقل"),
    "en": ("open", "go to", "show", "show me", "take me to", "switch to", "bring up", "jump to"),
}


def _screen_rules():
    """The screen rows, generated from the words rather than typed one by one.

    Two shapes per language: a verb and then the place ("open the core", «افتح النواة»), and the
    place on its own as the whole message ("core", «النواة»). The Arabic article is optional
    because it is glued to the name in speech and dropped in typing; the English "the" is
    optional for the same reason. A message that is a question about a file - "settings.json فيه
    إيه" - does not match either shape, because a verb has to put the person there or the place
    has to be the whole message.
    """
    rows = []
    for screen, names in SCREEN_WORDS.items():
        patterns = []
        for lang, words in GO_WORDS.items():
            for name in names.get(lang, ()):
                escaped = re.escape(name)
                if lang == "ar":
                    patterns.append(rf"(?:{'|'.join(map(re.escape, words))})\s*(?:ال)?{escaped}")
                    patterns.append(rf"^\s*{escaped}\s*[.!]?\s*$")
                else:
                    patterns.append(
                        rf"\b(?:{'|'.join(map(re.escape, words))})\s+(?:the\s+)?{escaped}\b")
                    patterns.append(rf"^\s*(?:the\s+)?{escaped}\s*[.!]?\s*$")
        rows.append(("screen.show", {"screen": screen}, tuple(patterns)))
    return rows


_UI = (
    ("diag.selfcheck", {}, (r"افحص التطبيق", r"\bselfcheck\b", r"\bself-check\b")),
    *_screen_rules(),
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


# A shape and a size, in the words people write them. The unit is not optional: "6x4" read as
# millimetres is a thousand times smaller than "6x4 متر", and a drawing at the wrong scale looks
# right on screen. A size with no unit is not read as millimetres - it is asked about.
_SHAPES = (
    ("rectangle", (r"\bمستطيل\b", r"\brectangle\b", r"\brect\b")),
    ("square", (r"\bمربع\b", r"\bsquare\b")),
    ("circle", (r"\bدايرة\b", r"\bدائرة\b", r"\bcircle\b")),
    ("line", (r"\bخط\b", r"\bline\b")),
)
_UNIT_MM = (
    ("متر", 1000.0), ("م", 1000.0), ("m", 1000.0),
    ("سم", 10.0), ("cm", 10.0),
    ("مم", 1.0), ("mm", 1.0),
)
_PAIR = re.compile(r"(\d+(?:[.,]\d+)?)\s*(?:x|×|\*)\s*(\d+(?:[.,]\d+)?)\s*(متر|مم|سم|cm|mm|m)?")
_ONE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(متر|مم|سم|cm|mm|m)")


def _mm(value: str, unit: str) -> float:
    for name, factor in _UNIT_MM:
        if unit == name:
            return float(value.replace(",", ".")) * factor
    raise KeyError(unit)


def _names_a_shape(text: str) -> bool:
    return any(re.search(p, text.lower() if p.isascii() else str(text or ""))
               for _name, patterns in _SHAPES for p in patterns)


def stated_geometry(text: str) -> dict | None:
    """The shape and the size a sentence states, in millimetres, or None.

    The numbers that were read are returned beside the numbers that were computed: `said` is the
    sentence's own words and `size_mm` is what they came to, so a misread of 6x4 m as 6x4 mm is
    visible on the screen instead of being drawn silently at a thousandth of the size.
    """
    lowered = str(text or "").lower()
    shape = None
    for name, patterns in _SHAPES:
        if any(re.search(p, lowered if p.isascii() else text) for p in patterns):
            shape = name
            break
    if shape is None:
        return None
    pair = _PAIR.search(text)
    if pair and pair.group(3):
        a = _mm(pair.group(1), pair.group(3))
        b = _mm(pair.group(2), pair.group(3))
        said = f"{pair.group(1)}x{pair.group(2)} {pair.group(3)}"
        unit = pair.group(3)
    else:
        one = _ONE.search(text)
        if one is None:
            return None
        a = b = _mm(one.group(1), one.group(2))
        said = f"{one.group(1)} {one.group(2)}"
        unit = one.group(2)
    size = [round(a, 3), round(b, 3)]
    return {"shape": shape, "size_mm": size, "said": said, "unit": unit,
            "said_mm": f"{size[0]:g} x {size[1]:g} mm"}


def _ring(shape: str, size: list) -> list:
    """The closed plan ring a stated size draws, in millimetres, from the origin."""
    w, h = float(size[0]), float(size[1])
    if shape in ("rectangle", "square"):
        return [[0.0, 0.0], [w, 0.0], [w, h], [0.0, h], [0.0, 0.0]]
    if shape == "line":
        return [[0.0, 0.0], [w, 0.0]]
    return []  # a circle is not a ring of points; it is refused rather than approximated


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
    # A sentence that states its own shape and size is not asking which drawing: the geometry
    # is in the words. The numbers are read here, in millimetres, and carried in the plan so the
    # screen can show what was read before anything is drawn.
    stated = stated_geometry(text)
    if stated is None and _names_a_shape(text):
        # A shape was named and a size was not read with a unit. Asking for the unit is the
        # difference between 6x4 m and 6x4 mm - a thousand times, and both look like a rectangle.
        return {"intent": "build", "kind": "ask", "path": "", "open_drawing": False,
                "tool": "draw.rectangle", "writes": True, "arguments": {},
                "question": "المقاس كام، وبإيه؟ (مثال: 6x4 متر، أو 6000x4000 مم)"}
    if stated is not None:
        return {"intent": "build", "kind": "words", "path": "", "open_drawing": False,
                "tool": "draw.rectangle", "writes": True,
                "geometry": stated, "ring": _ring(stated["shape"], stated["size_mm"]),
                "arguments": {"width_mm": stated["size_mm"][0], "height_mm": stated["size_mm"][1],
                              "at_mm": [0.0, 0.0], "unit": stated["unit"],
                              "said": stated["said"]},
                "said_mm": stated["said_mm"]}
    from_open = False
    if not path and open_drawing:
        path = str(open_drawing)
        from_open = True
    if not path:
        # A build verb with no drawing named is a question, not a silence. The ask was removed
        # once because the chat surface had stopped offering an attachment, so «ارسم موديل من
        # أنهي رسمة؟» asked for a file the person had no way to give. The chat carries a drawing
        # again and the attachment route is tested, so the question has an answer behind it now:
        # the build intent comes back as a question naming the way to answer it. A picture is
        # still a picture - the image chain answers above - and a sentence with no verb of ours
        # is still left to the model.
        for intent, patterns in _VERBS:
            if intent == "build" and any(re.search(p, lowered if p.isascii() else text) for p in patterns):
                return {"intent": "build", "kind": "ask", "path": "", "open_drawing": False,
                        "tool": "geometry_to_model", "writes": True, "arguments": {},
                        "question": "ارسم موديل من أنهي رسمة؟ ابعت الرسمة مع الرسالة، أو افتحها في النواة."}
        return None
    for intent, patterns in _VERBS:
        if intent == "inspect" and not _is_drawing(path):
            # "افتح الملف" is also how a person opens a Python file or a log. Only a drawing is
            # this layer's business; everything else stays with the model, which can talk.
            continue
        if any(re.search(p, lowered if p.isascii() else text) for p in patterns):
            spec = _TOOLS[intent]
            args = _arguments(intent, path)
            # The run log names the route that ran, and the name has to be one that exists: this
            # said "core_geometry", a tool the registry does not have, so a confirmed build died
            # on unknown_tool after the person had already said «نفّذ». A build turns the
            # drawing's entities into a canonical model through geometry_to_model.
            tool = "geometry_to_model" if intent == "build" else spec["tool"]
            return {"intent": intent, "tool": tool,
                    # A build is a write and it is gated as one: it puts a model on the Core
                    # page from a drawing the person named, and the person says «نفّذ» before it
                    # runs. Treating it as a read ran it from one sentence, which is the door the
                    # ticket work exists to close. A verify reads; an export is a write.
                    "writes": spec["writes"],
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


# The tools a plan may run, in the order they are preferred. A name written here is a
# preference, not a fact: it is resolved against the registry that will execute it, so a tool
# renamed in the registry is found by its next name, and a tool that is gone is refused by name
# before anything is called. Measured on 24 December: this file named "core_geometry", a tool the
# registry does not have, and a build the person had already confirmed died on unknown_tool.
_TOOL_CANDIDATES = {
    "build": ("geometry_to_model", "core_geometry"),
    "inspect": ("dwg.inspect",),
    "verify": ("model_verify",),
    "export": ("model_to_dxf",),
    "words": ("draw.rectangle",),
}


def resolve_tool(intent: str, kind: str, names) -> str | None:
    """The tool this plan will actually run, or None when the registry has none of them."""
    wanted = _TOOL_CANDIDATES.get(kind if kind == "words" else intent, ())
    have = set(names or ())
    for name in wanted:
        if name in have:
            return name
    return None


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
    # A build asks before it runs, like every other write: the question names the drawing and the
    # person says «نفّذ». Running read_drawing here from one sentence skipped the gate the ticket
    # work exists to keep - a build is a write, and a write runs on a yes.
    registry = app.chat_tools()
    # What the model is *offered* every message is the short list; what a sentence may *reach*
    # is the whole catalogue. `draw.rectangle` came off the fixed surface to keep the context
    # budget, and a sentence that states a size still runs it - so the name is resolved and the
    # call is made against the catalogue. Resolving against the short list would answer
    # `unknown_tool` for a tool the program has, which is the failure this comment exists for.
    catalogue = app.chat_catalogue() if hasattr(app, "chat_catalogue") else registry
    # The plan names a preference; the registry decides. A name that is not there is refused
    # here, with the names that are, rather than at the call with a stack of internals.
    resolved = resolve_tool(str(plan.get("intent") or ""), str(plan.get("kind") or ""),
                            catalogue.names())
    if resolved is None:
        return {"handled": True, "asked": False, "result": {"error": "unknown_tool"},
                "said": (f"مفيش أداة اسمها «{plan.get('tool')}» في البرنامج، فمفيش حاجة اتنفّذت. "
                         f"اللي موجود: {', '.join(sorted(catalogue.names()))}.")}
    plan = dict(plan, tool=resolved)
    # A rectangle stated in words writes nothing of the person's: it lands in the application's
    # own session model, which is a draft, so it runs on the message that asked for it. A build
    # from a drawing still asks, because that one writes the person's file.
    if plan.get("writes") and not plan.get("confirmed") and plan.get("kind") != "words":
        # The gate: nothing that changes a file runs from one message. The question names the
        # file and the operation, and the next message is the answer.
        return {"handled": True, "said": plan["question"], "result": {}, "asked": True}
    call = {"function": {"name": plan["tool"], "arguments": json.dumps(plan["arguments"])}}
    out = execute_call(catalogue, call, allow_writes=bool(plan.get("confirmed")))
    # A tool that asks before it writes asks a second time, from inside. The questions the
    # message already answered are answered; the rest go to the person with their ticket.
    body = _body(out)
    if body.get("status") == "needs_answers":
        answers = answers_from_the_words(body.get("questions") or [], plan)
        if answers is None:
            asked = "; ".join(str(q.get("question") or q.get("id") or "") for q in body.get("questions") or [])
            return {"handled": True, "asked": True, "result": body,
                    "said": f"الأداة سألت سؤال مش في كلامك، فمفيش حاجة اتنفّذت: {asked} "
                            f"(رقم الطلب {body.get('ticket')})."}
        again = dict(plan.get("arguments") or {})
        again["ticket"] = body.get("ticket")
        again["answers"] = answers
        out = execute_call(catalogue, {"function": {"name": plan["tool"],
                                                   "arguments": json.dumps(again)}},
                           allow_writes=True)
    said = _say(plan, out)
    answer = {"handled": True, "said": said, "result": out, "asked": False}
    # A drawing the engine just wrote is a drawing the window can show. The path is the one
    # the plan wrote - derived from the attachment the person sent, never from a model's
    # sentence - and it is sent only when that file is really there.
    if plan.get("kind") == "words" and out.get("ok"):
        # The model the tool just wrote is the drawing the window can show, and the path comes
        # from the tool's own answer - never from a sentence.
        shown = ""
        try:
            body = out.get("result")
            if isinstance(body, str):
                body = json.loads(body)
            shown = str((body or {}).get("path") or "")
        except Exception:  # noqa: BLE001 - a path that cannot be read is not shown
            shown = ""
        if shown and os.path.isfile(shown):
            answer["ui"] = {"action": "open_drawing", "value": shown}
    written = str(plan["arguments"].get("dxf_path") or "")
    if plan["intent"] == "export" and out.get("ok") and written and os.path.isfile(written):
        answer["ui"] = {"action": "open_drawing", "value": written}
    return answer


def _body(out: dict) -> dict:
    """The tool's own JSON body, whichever way it came back."""
    content = (out or {}).get("result") if isinstance(out, dict) else None
    if content is None:
        content = (out or {}).get("content") if isinstance(out, dict) else None
    if isinstance(content, str):
        try:
            content = json.loads(content)
        except Exception:  # noqa: BLE001 - not JSON is not an answer
            return {}
    return content if isinstance(content, dict) else {}


def answers_from_the_words(questions: list, plan: dict) -> dict | None:
    """The answers the person's own message already gave, or None when one question is not one.

    A tool that asks before it writes asks with a kind. `confirm` on a value the message itself
    carried - the drawing the person opened or attached - is a question the message answered, so
    it is answered. Anything else - a choice, a value nobody stated, a kind this does not know -
    is not answered here: it goes to the person with its ticket, because an agent that answers
    its own questions turns the gate into decoration.
    """
    known = dict(plan.get("arguments") or {})
    if plan.get("path"):
        known.setdefault("entities_path", plan["path"])
        known.setdefault("dwg_path", plan["path"])
    answers: dict = {}
    for q in questions or []:
        qid = str(q.get("id") or "")
        kind = str(q.get("kind") or "")
        if kind != "confirm" or qid not in known:
            return None
        answers[qid] = True
    return answers or None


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
        if plan.get("kind") == "words":
            g = plan.get("geometry") or {}
            size = g.get("size_mm") or [0, 0]
            area = round(float(size[0]) * float(size[1]) / 1e6, 3)
            return (f"رسمت مستطيل {size[0]:g} × {size[1]:g} مم (زي ما كتبت: {g.get('said', '')})، "
                    f"والمساحة {area:g} م². الرسمة على المسقط.")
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
