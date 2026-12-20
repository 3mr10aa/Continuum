"""Which tools change something, which of them destroy, and what a refusal has to say.

The owner's instruction today is full read and full write from the model: a model that can only
read is not driving the program. It does not repeal the other instruction he has given more than
once, that a delete needs his permission. So the surface needs three classes rather than the two
it has had until now, and the class comes from the program's own tables wherever a table exists:

- `read`        nothing changes;
- `write`       something changes and can be undone by doing it again - a build, an export, a
                save, a value set;
- `destructive` deletes, erases, purges, overwrites or uninstalls, or the tool is declared
                destructive by its own permission class;
- `spend`       reaches a provider and costs money.

A refusal is a sentence a person can act on: it names the tool, says what the tool would do, and
says what would have to happen for it to run. "Requires approval" on its own is the class of
message that has cost him a day more than once.
"""
from __future__ import annotations

from .registry import ToolSpec

# The verbs that destroy. This is a naming rule, and naming rules are weak, which is why the
# permission class is checked first and why a tool whose own table says `destructive` is caught
# even when its name says nothing.
DESTRUCTIVE_VERBS = ("delete", "erase", "remove", "purge", "overwrite", "uninstall", "destroy",
                     "wipe", "reset", "clear", "drop", "truncate", "format", "unlink", "rmdir",
                     "kill")

READ = "read"
WRITE = "write"
DESTRUCTIVE = "destructive"
SPEND = "spend"

# Tools that ask the person for a ticket on every call, even on the path where writes are
# allowed. A setting change is the case this exists for: it outlives the process, so the person's
# approval of this exact call is the point, and a standing automation grant is not a substitute
# for it. The list itself is declared once in `tool_classes`, beside the classes, and read here -
# so the next tool that needs the same gate is one line in one list, not a second gate.
from .tool_classes import ALWAYS_TICKET as _ALWAYS_TICKET

ALWAYS_TICKET = frozenset(_ALWAYS_TICKET)


def classify(spec: ToolSpec) -> str:
    """What this tool would do, from its own permission class first and its name second."""
    name = str(spec.name or "").lower()
    permission = str(spec.permission or "read")
    if permission == DESTRUCTIVE:
        return DESTRUCTIVE
    if any(verb in name for verb in DESTRUCTIVE_VERBS):
        return DESTRUCTIVE
    if permission == SPEND:
        return SPEND
    if permission in ("write", "index_write") or spec.requires_approval:
        return WRITE
    return READ


def refusal(spec: ToolSpec) -> str | None:
    """Why this tool may not run on a path that allows writes, or None when it may.

    Reads run. Writes run - that is the instruction. Destructive tools and anything that spends
    money do not, and the sentence says so in terms that lead somewhere.
    """
    if spec.name in ALWAYS_TICKET:
        # A write that survives the process: the person approves this call, every time.
        return (f"{spec.name} changes a setting that outlives this program, so it needs his "
                f"approval for this exact call. Nothing was changed.")
    kind = classify(spec)
    if kind == READ or kind == WRITE:
        return None
    if kind == SPEND:
        return (f"{spec.name} calls a provider and costs money, so it needs his approval first. "
                f"Nothing was sent and nothing was charged.")
    return (f"{spec.name} deletes or overwrites something, so it needs his approval before it "
            f"runs, and this path cannot ask him yet. Nothing was changed.")


# The sentence the person reads, in his language. The English above is the log line: the
# engine's own sentences never reach the screen, and a refusal he cannot read is the same as
# no refusal at all.
AR = {
    WRITE: ("«{name}» بيغيّر حاجة على الجهاز، ومحتاج موافقتك قبل ما ينفّذ. "
            "مفيش أي حاجة اتغيّرت. رقم الطلب: {ticket}"),
    DESTRUCTIVE: ("«{name}» بيمسح أو بيستبدل حاجة، ومحتاج موافقتك قبل ما ينفّذ. "
                  "مفيش أي حاجة اتغيّرت. رقم الطلب: {ticket}"),
    SPEND: ("«{name}» بيتصل بجهة برّه وبيكلّف فلوس، ومحتاج موافقتك قبل ما ينفّذ. "
            "مفيش حاجة اتبعتت ومفيش فلوس اتخصمت. رقم الطلب: {ticket}"),
}


def sentence_ar(spec: ToolSpec, ticket_id: str) -> str:
    """The refusal in Arabic, naming the tool, saying nothing changed, carrying the ticket."""
    kind = classify(spec)
    return AR.get(kind, AR[WRITE]).format(name=spec.name, ticket=ticket_id)


def describe(spec: ToolSpec) -> dict:
    """The class, for a catalogue entry a model reads before choosing."""
    kind = classify(spec)
    return {"needs_approval": kind in (DESTRUCTIVE, SPEND), "kind": kind}
