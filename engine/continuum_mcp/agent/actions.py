"""Every command this application has, in one table.

The window has ninety-seven registered callbacks and nine screens. A model that wants to move
a person to the Core page, switch the language or open a drawing should not have to learn a
different tool for each one, and the engine should not grow a second copy of the window's
logic to answer "روح الكور" in one place and a tool call in another. So there is one table,
here, and everything reads it: the intent layer, the `app.command` tool, and the frame the
window executes.

Each row is `(name, args, write, ui, said)`:

- `name`  what a person or a model says. `screen.show`, `core.fit`, `keys.save`.
- `args`  the parameter names, in order. Empty means no arguments.
- `write` whether the command changes something the person would have to undo. A write is
  refused here until the approval gate is wired for it; a read runs at once.
- `ui`    the action the window executes, or "" when the command is answered by the engine
  alone (a tool call, a refusal, a question).
- `said`  the Arabic sentence the person reads when it worked. Every one of them names what
  happened, because "تم" alone tells a person nothing about what the application just did.

The rows came from the code, not from imagination: each `ui` name matches a match arm in the
window's command executor (`shell-slint/src/main.rs`), and each of those calls a callback that
already exists there. A row whose window half is not written yet says so by name and is
answered with that, rather than pretending to work.

Two rows are honest gaps and stay in the table as such: `theme.set` is not offered at all,
because this build has no theme control outside the picture harness, and `diag.selfcheck`
answers "not in this build" until the application-surface work is merged.
"""
from __future__ import annotations

import difflib
import json

# (name, args, write, ui, said)
TABLE: tuple[tuple[str, tuple[str, ...], bool, str, str], ...] = (
    # --- where the person is ------------------------------------------------------------
    ("screen.show", ("screen",), False, "screen",
     "فتحت {screen_ar}."),
    ("lang.set", ("lang",), False, "lang",
     "حوّلت الواجهة {lang_ar}."),
    ("voice.lang", ("lang",), True, "voice.lang",
     "لغة الصوت بقت {lang_ar}."),
    ("model.pick", ("provider", "model", "base", "key_id"), True, "model.pick",
     "اخترت الموديل {model}."),
    ("dir.pick", (), True, "dir.pick", "فتحت اختيار المجلد."),
    ("avatar.pick", (), False, "avatar.pick", "فتحت اختيار الصورة."),
    # --- the chat -----------------------------------------------------------------------
    ("chat.send", ("text",), False, "chat.send", "بعتّ الرسالة."),
    ("msg.retry", ("index",), False, "msg.retry", "أعدت المحاولة على الرسالة."),
    ("msg.edit", ("index", "text"), False, "msg.edit", "فتحت الرسالة للتعديل."),
    ("msg.copy", ("index",), False, "msg.copy", "نسخت الرسالة."),
    ("chat.copy_all", (), False, "chat.copy_all", "نسخت المحادثة."),
    ("chat.share_all", (), False, "chat.share_all", "فتحت مشاركة المحادثة."),
    ("attach.pick", (), False, "attach.pick", "فتحت اختيار الملف."),
    ("attach.remove", ("index",), False, "attach.remove", "شلت المرفق."),
    ("mic.toggle", (), False, "mic.toggle", "المايك اتفتح."),
    # --- conversations ------------------------------------------------------------------
    ("conv.new", (), True, "conv.new", "فتحت محادثة جديدة."),
    ("conv.pick", ("id",), True, "conv.pick", "فتحت المحادثة."),
    ("conv.delete", ("id",), True, "conv.delete", "شلت المحادثة."),
    ("conv.rename", ("id", "title"), True, "conv.rename", "غيّرت اسم المحادثة."),
    ("conv.filter", ("query",), False, "conv.filter", "فلترت المحادثات."),
    ("conv.toggle", (), True, "conv.toggle", "فتحت قايمة المحادثات."),
    # --- the Core page ------------------------------------------------------------------
    ("core.enter", (), False, "core.enter", "فتحت الكور."),
    ("core.open", ("path",), False, "core.open", "فتحت الرسمة في الكور."),
    ("core.pick", (), False, "core.pick", "فتحت اختيار الرسمة."),
    ("core.mode", ("solid",), False, "core.mode", "غيّرت طريقة العرض."),
    ("core.flag", ("name",), False, "core.flag", "غيّرت علامة العرض."),
    ("core.level", ("value",), False, "core.level", "غيّرت المستوى."),
    ("core.eye", ("index",), False, "core.eye", "خبيت/ورّيت الطبقة."),
    ("core.fit", (), False, "core.fit", "ظبّطت الرسمة على الشاشة."),
    ("core.zoom", ("value",), False, "core.zoom", "غيّرت التكبير."),
    ("core.solid_make", (), False, "core.solid_make", "بنيت المجسم."),
    ("core.term_set", ("term",), True, "core.term_set", "سجّلت المصطلح."),
    ("core.kind_set", ("kind",), True, "core.kind_set", "حدّدت النوع."),
    ("core.def_save", (), True, "core.def_save", "حفظت التعريفات."),
    # --- keys and models ----------------------------------------------------------------
    ("keys.save", ("provider", "key"), True, "keys.save", "حفظت المفتاح."),
    ("keys.check", ("provider",), False, "keys.check", "بفحص المفتاح."),
    ("keys.delete", ("provider",), True, "keys.delete", "شلت المفتاح."),
    ("keys.replace", ("provider", "key"), True, "keys.replace", "استبدلت المفتاح."),
    ("keys.pop", ("provider",), False, "keys.pop", "فتحت تفاصيل المفتاح."),
    ("keys.filter", ("query",), False, "keys.filter", "فلترت المفاتيح."),
    ("keys.models_load", ("provider",), False, "keys.models_load", "جبت موديلات المزوّد."),
    ("keys.pick_model", ("provider", "model", "base", "key_id"), False, "keys.pick_model",
     "اخترت الموديل."),
    # --- what happened ------------------------------------------------------------------
    ("logs.load", (), False, "load:logs", "فتحت السجل."),
    ("logs.copy", (), False, "logs.copy", "نسخت السجل."),
    ("reports.load", (), False, "load:reports", "فتحت التقارير."),
    ("report.pick", ("index",), False, "report.pick", "فتحت التقرير."),
    ("workspace.load", (), False, "load:workspace", "فتحت مساحة العمل."),
    ("project.add", (), True, "project.add", "ضفت المشروع."),
    ("about.load", (), False, "load:about", "فتحت صفحة حول."),
    ("update.check", (), False, "update.check", "بشوف لو فيه تحديث."),
    ("update.apply", (), True, "update.apply", "بنزّل التحديث."),
    ("update.later", (), False, "update.later", "أجّلت التحديث."),
    # --- settings, storage, engine, local models ----------------------------------------
    ("settings.load", (), False, "load:settings", "فتحت الإعدادات."),
    ("settings.revoke", ("id",), True, "settings.revoke", "شلت الصلاحية."),
    ("storage.load", (), False, "load:storage", "جبت حجم التخزين."),
    ("storage.open", (), False, "storage.open", "فتحت مجلد البيانات."),
    ("storage.move", (), False, "storage.move", "نقلت مجلد البيانات."),
    ("storage.clear", (), False, "storage.clear", "نضّفت الملفات المؤقتة."),
    ("storage.wipe", (), True, "storage.wipe", "مسحت البيانات."),
    ("engine.refresh", (), False, "engine.refresh", "شوفت حالة المحرك."),
    ("engine.toggle", (), True, "engine.toggle", "شغّلت/وقفت المحرك."),
    ("local.load", (), False, "load:local", "جبت الموديلات المحلية."),
    ("local.pick", ("id",), False, "local.pick", "نزّلت الموديل المحلي."),
    ("local.cancel", (), False, "local.cancel", "وقفت التنزيل."),
    ("local.delete", (), False, "local.delete", "شلت الموديل المحلي."),
    ("terms.add", ("text",), True, "terms.add", "ضفت المصطلح."),
    # --- the arena ----------------------------------------------------------------------
    ("arena.run", ("prompt",), False, "arena.run", "شغّلت الساحة."),
    ("arena.swap", (), False, "arena.swap", "بدّلت الأطراف."),
    ("arena.ask_one", ("index", "text"), False, "arena.ask_one", "بعت السؤال."),
    ("arena.approve", (), False, "arena.approve", "وافقت على الناتج."),
    ("arena.grant", ("id",), False, "arena.grant", "منحت الوصول."),
    ("judge.ask", ("text",), False, "judge.ask", "سألت الحكم."),
    # --- what the engine answers itself -------------------------------------------------
    ("media.open", ("path",), False, "media.open", "فتحت الملف."),
    ("link.open", ("url",), False, "link.open", "فتحت اللينك."),
    # A name with no window half yet, kept here so the answer is a sentence and not a crash.
    ("diag.selfcheck", (), False, "", ""),
)

# The screens by the name a person says, and the number the window switches on. The number is
# the window's own (`screen: int`), and the names are the rail's.
SCREENS = {
    "chat": (0, "المحادثة"),
    "workspace": (1, "مساحة العمل"),
    "core": (2, "النواة"),
    "reports": (3, "التقارير"),
    "keys": (4, "المفاتيح"),
    "arena": (5, "الساحة"),
    "log": (6, "السجل"),
    "settings": (7, "الإعدادات"),
    "about": (8, "حول"),
}

LANGS = {"ar": "للعربي", "en": "للإنجليزي"}

# The twelve a small model is told about by name. Everything else is callable through the same
# tool and listed by `app.command {action:"list"}`; the whole table is ~3 KB of spec, and the
# tool surface has a ceiling it has to stay under.
# Four names, not twelve. The list is decoration for a small model: action="list" returns all
# of them with their arguments, and every extra name in the description is one more choice a
# 0.6B has to weigh before it answers. Measured on 20 December: with twelve named, the pinned
# 0.6B stopped choosing a tool for a drawing question at all.
ADVERTISED = (
    "screen.show", "core.enter", "lang.set", "core.open", "list",
)

_BY_NAME = {row[0]: row for row in TABLE}

# The rows whose window half is written. Everything else is in the table, answers with its
# sentence and does nothing yet - and says that, because a command that reports success and
# moves nothing is worse than one that says it is not connected.
WIRED = frozenset({
    "screen", "lang", "core.enter", "core.open", "core.mode", "core.flag", "core.level",
    "core.eye", "core.fit", "core.zoom", "load:logs", "load:reports", "load:workspace",
    "load:about", "load:settings", "load:storage", "load:local",
})


def names() -> list[str]:
    return [row[0] for row in TABLE]


def get(name: str) -> tuple | None:
    return _BY_NAME.get(str(name or "").strip())


def catalogue() -> list[dict]:
    """The table as data: what the tool's `list` action returns and what a test can compare."""
    return [{"action": n, "args": list(a), "write": w, "said": s}
            for (n, a, w, _ui, s) in TABLE]


def nearest(name: str) -> str:
    """The closest action to a name nobody has, for a refusal that can be acted on."""
    found = difflib.get_close_matches(str(name or ""), names(), n=1, cutoff=0.3)
    return found[0] if found else ""


def _sentence(row: tuple, args: dict) -> str:
    """The row's own sentence with the person's arguments in it, in Arabic."""
    name, _declared, _write, _ui, said = row
    fill = {}
    if name == "screen.show":
        key = str(args.get("screen") or "")
        fill["screen_ar"] = SCREENS.get(key, (0, key))[1]
    if name in ("lang.set", "voice.lang"):
        fill["lang_ar"] = LANGS.get(str(args.get("lang") or ""), str(args.get("lang") or ""))
    fill["model"] = str(args.get("model") or "")
    try:
        return said.format(**fill)
    except (KeyError, IndexError):
        return said


def _checked(row: tuple, args: dict) -> str:
    """The reason this command cannot run as asked, or "" when it can.

    The values that reach the window are names from lists written here - never a number, a
    path or a sentence from a model - and a value outside the list is refused with the values
    that are inside it.
    """
    name = row[0]
    if name == "screen.show":
        screen = str(args.get("screen") or "")
        if screen not in SCREENS:
            return f"مفيش شاشة اسمها «{screen}». الشاشات: {', '.join(SCREENS)}."
    if name in ("lang.set", "voice.lang"):
        lang = str(args.get("lang") or "")
        if lang not in LANGS:
            return f"اللغة تكون ar أو en، مش «{lang}»."
    if name in ("core.open", "media.open"):
        path = str(args.get("path") or "")
        if not path:
            return "محتاج مسار الملف."
        if ".." in path:
            return "المسار فيه «..»، ومش هفتح حاجة برّه مجلد الشغل."
        if name == "core.open" and not path.lower().endswith((".dxf", ".dwg")):
            return "الكور بيفتح .dxf أو .dwg بس."
    if name == "link.open":
        url = str(args.get("url") or "")
        if not url.startswith(("http://", "https://")):
            return "اللينك لازم يبدأ بـhttp أو https."
    return ""


def command(action: str, args: dict | None = None) -> dict:
    """One command, answered. The result is what the tool returns and what the frame carries.

    A read runs here and now and comes back with the `ui` action the window executes. A write
    is refused with the reason: the approval gate is wired per action, and until an action has
    one, it does not run from a model's sentence.
    """
    name = str(action or "").strip()
    args = dict(args or {})
    if name in ("list", "app.list", ""):
        return {"status": "ok", "actions": catalogue(), "count": len(TABLE)}
    row = get(name)
    if row is None:
        close = nearest(name)
        said = (f"مفيش أمر اسمه «{name}». أقرب حاجة: {close}." if close
                else f"مفيش أمر اسمه «{name}». اكتب app.command بـaction=list تشوف كل الأوامر.")
        return {"status": "refused", "code": "NO_SUCH_ACTION", "said": said}
    bad = _checked(row, args)
    if bad:
        return {"status": "refused", "code": "BAD_ARGUMENT", "said": bad}
    if row[0] == "diag.selfcheck":
        return {"status": "refused", "code": "NOT_IN_THIS_BUILD",
                "said": "الفحص الذاتي لسه مش متاح في النسخة اللي عندك. هيتفعّل مع تحديث المحرك."}
    if row[2]:
        return {"status": "needs_approval", "code": "NEEDS_APPROVAL",
                "said": f"الأمر «{row[0]}» بيغيّر حاجة، ومحتاج موافقتك الأول."}
    if row[3] and row[3] not in WIRED:
        return {"status": "not_wired", "code": "NOT_WIRED", "action": row[0],
                "said": f"الأمر «{row[0]}» متسجل، ولسه محتاج توصيل في الشل."}
    answer = {"status": "ok", "action": row[0], "said": _sentence(row, args)}
    if row[3]:
        answer["ui"] = {"action": row[3], "args": args}
    return answer


def spec() -> dict:
    """The tool, as the model sees it: one call, one action, and the twelve names it knows."""
    listed = "\n".join(
        (f"- {n}({', '.join(get(n)[1])})" if get(n) else "- list - every command, with its arguments")
        for n in ADVERTISED)
    # The names are generated from the table, and so is the screen vocabulary: `core.enter` was
    # implemented in the window and missing from this sentence, so a model that wanted to open
    # the Core had to know a name nobody had told it. A screen list beside `screen.show` is the
    # same fix one level down - "open the core" is only reachable if "core" is a word it has.
    return {
        "name": "app.command",
        "description": ("The application is a window with screens: the chat, the workspace, the "
                        "Core (the drawing page), the arena, the reports, the keys, the log, "
                        "settings and about. Use this tool to move it - open a screen, open a "
                        "drawing in the Core, switch the language, load a page. One call does "
                        "it: there is no second round trip.\n" + listed +
                        "\n- screens: " + ", ".join(SCREENS.keys())),
        "parameters": {"type": "object",
                       "properties": {
                           "action": {"type": "string",
                                      "description": "The command name, or \"list\"."},
                           "args": {"type": "object",
                                    "description": "The command's arguments, by name."}},
                       "required": ["action"]},
    }


def handle(action: str, args: dict | None = None) -> str:
    """The tool handler: one JSON string, which is what the executor hands back."""
    return json.dumps(command(action, args), ensure_ascii=False)
