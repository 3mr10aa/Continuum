"""Which model answers a message, and why - the rule the engine owns.

The window never picks a model on its own and never guesses. It sends the message
and the engine answers with the model it chose and one line saying why, in words
a person can read.

Two halves, both written rules rather than a model:

* the message is sized: how much it asks, how long it is, whether it carries code
  or an attachment, and whether it is written in Arabic.
* the model is placed in a tier: the id a provider itself lists is read by family
  ("mini", "flash", "haiku", "8b" are the small ones; "pro", "opus", "70b",
  "reason" are the large ones). No number here is invented: a family that no rule
  recognises stays "unknown" and is never preferred.

Nothing here spends a call: choosing costs no request and no memory. The fallback
when the chosen model fails is Amr's deferred decision and is deliberately absent.
"""
from __future__ import annotations

import re

SMALL, MEDIUM, LARGE, UNKNOWN = "small", "medium", "large", "unknown"

# Ordered: the first family that matches wins, because "gpt-4o-mini" contains
# "gpt-4o" and is the small one. Each line says what the family is, so a reader can
# disagree with the placement instead of guessing at it.
FAMILIES: list[tuple[str, str, str]] = [
    (r"mini|nano|lite|flash|haiku|tiny|instant|small|air|-8b|-7b|-4b|-3b|-1b", SMALL,
     "the provider's small line"),
    (r"opus|reason|thinking|-70b|-72b|-120b|max|pro(?!mpt)|large|ultra|gpt-4-turbo", LARGE,
     "the provider's large line"),
    (r"sonnet|medium|chat|instruct|turbo|gpt-4o|gpt-4\.1|gemini-2\.5|deepseek", MEDIUM,
     "a general-purpose line"),
]

CODE_MARKERS = ("```", "def ", "class ", "function ", "import ", "select ", "<?xml", "{\n", ";\n", "#include", "public static")
CODE_EXT = re.compile(r"\.(py|rs|js|ts|tsx|jsx|cpp|c|h|java|kt|go|sql|json|yaml|yml|toml|cs|rb|php)\b", re.I)
ARABIC = re.compile(r"[\u0600-\u06FF]")
# "١-", "2)", "3 ." - the shape of a message that asks several things, inline or
# one per line. Arabic-Indic digits included: he writes them.
ENUM = re.compile(r"(?:^|\s)([0-9\u0660-\u0669]{1,2})\s*[-.)]\s")


def _asks(text: str) -> int:
    """How many things the message asks for: question marks plus a numbered list."""
    q = len(re.findall(r"[?\u061F]", text))
    listed = len(ENUM.findall(text))
    return max(q, listed) if listed >= 2 else q + listed


def _code(text: str) -> bool:
    low = text.lower()
    return any(k in low for k in CODE_MARKERS) or bool(CODE_EXT.search(text))


def tier_of(model_id: str) -> tuple[str, str]:
    """The tier a model id belongs to, and the family that put it there."""
    m = (model_id or "").lower()
    for pattern, tier, note in FAMILIES:
        if re.search(pattern, m):
            return tier, note
    return UNKNOWN, "a family no rule knows"


def size_message_coded(text: str, has_attachment: bool = False,
                       has_code_file: bool = False) -> tuple[str, str, str]:
    """The tier, the engine's own English line, and a stable code for the interface.

    The engine owns the decision, the interface owns the language: the code plus
    its parameters travel with the answer, and the shell renders the Arabic. A
    code never changes meaning when the wording does.
    """
    tier, why = size_message(text, has_attachment, has_code_file)
    code = {
        "a message that carries a file to read": "attachment",
        "a message with code in it": "code",
        "a long message, or one that asks several things": "long_multi",
        "a short question with one thing in it": "short_single",
        "an ordinary message": "ordinary",
    }.get(why, "unknown")
    return tier, why, code


def size_message(text: str, has_attachment: bool = False, has_code_file: bool = False) -> tuple[str, str]:
    """What the message asks for, in the engine's own words.

    Measured in words, not characters: Arabic says the same thing in fewer
    characters than English, and a character threshold called a full sentence a
    short question. The counts are here so the rule can be argued with.
    """
    t = text or ""
    words = len(t.split())
    asks = _asks(t)
    if has_attachment:
        return LARGE, "a message that carries a file to read"
    if has_code_file or _code(t):
        return LARGE, "a message with code in it"
    # 55 words in one Arabic paragraph is a brief, not a question: commas are how
    # he strings the asks together, so they count as much as a numbered list.
    if words > 40 or asks >= 3 or t.count("\u060C") >= 4:
        return LARGE, "a long message, or one that asks several things"
    if words <= 8 and asks <= 1:
        return SMALL, "a short question with one thing in it"
    return MEDIUM, "an ordinary message"


def choose(models: list[str], text: str, has_attachment: bool = False,
           has_code_file: bool = False) -> dict:
    """The model for this message, the tier it needs, and one line saying why."""
    need, why_need = size_message(text, has_attachment, has_code_file)
    placed = [(m, *tier_of(m)) for m in models or []]
    known = [p for p in placed if p[1] != UNKNOWN]
    pick = None
    for m, tier, note in known:
        if tier == need:
            pick = (m, note)
            break
    # Nothing in the wanted tier: a small message can be served by anything, a
    # large one may not, so an ordinary model is the safe step, never a small one.
    if pick is None:
        for want in ((MEDIUM,) if need == SMALL else (LARGE, MEDIUM)):
            for m, tier, note in known:
                if tier == want:
                    pick = (m, note)
                    break
            if pick:
                break
    if pick is None:
        if not placed:
            return {"model": "", "tier": need, "why": "no model is available to answer"}
        pick = (placed[0][0], placed[0][2])
    model, note = pick
    _tier, _why, code = size_message_coded(text, has_attachment, has_code_file)
    return {"model": model, "tier": need,
            "why": f"{why_need} - {model} is {note}",
            # The code and the model are what the interface needs to say this in
            # Arabic; the English sentence stays for logs and for the CLI.
            "why_code": code, "why_args": {"model": model, "tier": need}}


# ---- the fixed question set, and the rule run against it -----------------
# Every entry carries the tier a careful person would want. The set is fixed so
# the same measurement can be repeated after any change to the rule.
QUESTIONS: list[dict] = [
    {"id": "greeting", "text": "هاي", "want": SMALL},
    {"id": "one-liner", "text": "يعني إيه Load Bearing Wall؟", "want": SMALL},
    {"id": "define", "text": "اكتبلي تعريف قصير للـ Revit Families", "want": SMALL},
    {"id": "ordinary", "text": "عايز أعرف الفرق بين المرحلة التصميمية والتنفيذية في مشروع سكني، وامتى أبدأ كل واحدة.", "want": MEDIUM},
    {"id": "explain", "text": "اشرحلي إزاي بيتم حساب الأحمال على كمرة خرسانية، والخطوات بالترتيب، وكل خطوة محتاجة إيه من البيانات.", "want": MEDIUM},
    {"id": "long-brief", "text": "مشروع فيلا دورين وملحق، مساحة الأرض ٤٠٠ متر، عايز خطة عمل كاملة من أول التصميم لحد التسليم، مع الجدول الزمني لكل مرحلة، والملفات اللي هتطلع من كل مرحلة، ومين المسؤول عن كل خطوة، وإزاي نتعامل مع تعديلات العميل في النص، وإيه اللي يحصل لو التأخير زاد عن شهر كامل في أي مرحلة من المراحل دي.", "want": LARGE},
    {"id": "multi-ask", "text": "عايز ١- جدول كميات للخرسانة ٢- مقارنة بين نوعين عزل ٣- تكلفة تقديرية للمتر", "want": LARGE},
    {"id": "code-python", "text": "ده كود:\n```python\ndef area(w, h):\n    return w * h\n```\nليه بيرجع None لما العرض صفر؟", "want": LARGE},
    {"id": "code-sql", "text": "SELECT level, count(*) FROM elements GROUP BY level;  السطر ده بيرجع مستويات فاضية، إزاي أفلترها؟", "want": LARGE},
    {"id": "file", "text": "بص على الملف ده وقوللي فيه كام شقة", "attachment": True, "want": LARGE},
    {"id": "file-code", "text": "راجع الملف", "attachment": True, "has_code_file": True, "want": LARGE},
]

# Model ids a real provider lists, used only to exercise the tier rule.
SAMPLE_MODELS = [
    "gpt-4o-mini", "gpt-4o", "gemini-2.5-flash", "gemini-2.5-pro",
    "claude-3-5-haiku-20241022", "claude-3-5-sonnet-20241022",
    "llama-3.1-8b-instant", "llama-3.3-70b-versatile", "deepseek-chat",
    "gpt-4.1", "o3-mini", "mistral-large",
]


def selftest() -> dict:
    hits, rows = 0, []
    for q in QUESTIONS:
        got = choose(SAMPLE_MODELS, q["text"], q.get("attachment", False), q.get("has_code_file", False))
        ok = got["tier"] == q["want"]
        hits += 1 if ok else 0
        rows.append({**q, **got, "ok": ok})
    return {"total": len(QUESTIONS), "hits": hits, "rows": rows}


# Written after the rule above was tuned, so this set is the honest measure: the
# rule never saw these sentences.
HELD_OUT: list[dict] = [
    {"id": "h-thanks", "text": "تمام شكراً", "want": SMALL},
    {"id": "h-define", "text": "إيه الفرق بين Beam و Column؟", "want": SMALL},
    {"id": "h-advice", "text": "أنا بفكر أشتغل في التصميم الإنشائي بدل المعماري، إيه اللي محتاج أتعلمه الأول؟", "want": MEDIUM},
    {"id": "h-compare", "text": "قارن بين الخرسانة الجاهزة والموقعية من ناحية الوقت والتكلفة والجودة، وقوللي إمتى أختار كل واحدة في مشروع سكني متوسط.", "want": MEDIUM},
    {"id": "h-plan", "text": "عايز خطة لتسليم مشروع مدرسة: المراحل، والملفات اللي تطلع من كل مرحلة، والمسؤولين، والوقت المتوقع لكل مرحلة، وإزاي نتعامل مع تعديلات المالك، وإيه اللي يحصل لو الوزارة طلبت تغيير في التصميم بعد الاعتماد، ومين بيتحمّل التكلفة في الحالة دي.", "want": LARGE},
    {"id": "h-code", "text": "public static void main(String[] args) { }  الكود ده مش بيطبع حاجة، ليه؟", "want": LARGE},
]


def held_out() -> dict:
    hits, rows = 0, []
    for q in HELD_OUT:
        got = choose(SAMPLE_MODELS, q["text"], q.get("attachment", False), q.get("has_code_file", False))
        ok = got["tier"] == q["want"]
        hits += 1 if ok else 0
        rows.append({**q, **got, "ok": ok})
    return {"total": len(HELD_OUT), "hits": hits, "rows": rows}


if __name__ == "__main__":
    r = selftest()
    for row in r["rows"]:
        mark = "ok  " if row["ok"] else "MISS"
        print(f'{mark} {row["id"]:12} want={row["want"]:6} got={row["tier"]:6} {row["model"]:32} {row["why"]}')
    print(f'\ntuning set  {r["hits"]}/{r["total"]}')
    h = held_out()
    for row in h["rows"]:
        mark = "ok  " if row["ok"] else "MISS"
        print(f'{mark} {row["id"]:12} want={row["want"]:6} got={row["tier"]:6} {row["model"]:32} {row["why"]}')
    print(f'held-out set {h["hits"]}/{h["total"]}')
